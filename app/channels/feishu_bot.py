"""飞书渠道：长连接（WebSocket）模式，本机直接跑，不需要公网回调地址。

线程模型：
- 主线程：飞书长连接，接收消息、底部菜单点击、卡片按钮回调
- 后台线程：调度器，每 TICK_SECONDS 扫一次到期 / 超时
- Timer 线程：延迟解锁「留下」按钮
"""
import json
import logging
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

import lark_oapi as lark
import requests
from lark_oapi.api.application.v6 import P2ApplicationBotMenuV6
from lark_oapi.api.im.v1 import (
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImMessageReceiveV1,
    PatchMessageRequest,
    PatchMessageRequestBody,
)
from lark_oapi.core.http import transport as lark_transport
from lark_oapi.core.token import TokenManager
from lark_oapi.event.callback.model.p2_card_action_trigger import (
    P2CardActionTrigger,
    P2CardActionTriggerResponse,
)
from requests.adapters import HTTPAdapter

from .. import bilibili, config, douyin, llm, xhs
from .. import messages as M
from ..service import decide, handle_text
from ..store import Item, Store
from . import feishu_cards as C

CH = "feishu"
log = logging.getLogger(CH)
store = Store()
client: lark.Client | None = None
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="feishu-io")


def _enable_http_keepalive():
    """飞书官方 SDK 默认每次用 requests.request() 新建连接。
    换成带连接池的 Session，省掉每次点击 200~400ms 的 TCP+TLS 握手。
    """
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    lark_transport.requests = session

MENU_VIEW_MAP = {
    "menu_list": "list",
    "menu_categories": "categories",
    "menu_archived": "archived",
    "menu_stats": "stats",
}
MENU_SPECIAL_MAP = {
    "menu_sync_xhs": "sync_xhs",
    "menu_sync_all": "sync_all",
    "menu_accounts": "accounts",
}


# —— 发送 / 更新 ——
def _send_raw(receive_id: str, receive_id_type: str, msg_type: str, content: dict):
    t0 = time.perf_counter()
    req = (
        CreateMessageRequest.builder()
        .receive_id_type(receive_id_type)
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(receive_id)
            .msg_type(msg_type)
            .content(json.dumps(content, ensure_ascii=False))
            .build()
        )
        .build()
    )
    resp = client.im.v1.message.create(req)
    ms = (time.perf_counter() - t0) * 1000
    if not resp.success():
        log.warning("send failed (%.0fms): %s %s", ms, resp.code, resp.msg)
        return None
    log.info("[perf] send %s -> %.0fms", msg_type, ms)
    return resp.data


def send(chat_id: str, msg_type: str, content: dict) -> str | None:
    data = _send_raw(chat_id, "chat_id", msg_type, content)
    return data.message_id if data else None


def send_text(chat_id: str, text: str):
    send(chat_id, "text", {"text": text})


def send_card(chat_id: str, card: dict) -> str | None:
    return send(chat_id, "interactive", card)


def send_image_file(chat_id: str, path: str) -> bool:
    try:
        with open(path, "rb") as f:
            req = (
                CreateImageRequest.builder()
                .request_body(CreateImageRequestBody.builder().image_type("message").image(f).build())
                .build()
            )
            resp = client.im.v1.image.create(req)
        if not resp.success():
            log.warning("upload image failed: %s %s", resp.code, resp.msg)
            return False
        return send(chat_id, "image", {"image_key": resp.data.image_key}) is not None
    except Exception as e:
        log.warning("send_image_file failed: %s", e)
        return False


def patch_card(message_id: str, card: dict) -> bool:
    req = (
        PatchMessageRequest.builder()
        .message_id(message_id)
        .request_body(
            PatchMessageRequestBody.builder().content(json.dumps(card, ensure_ascii=False)).build()
        )
        .build()
    )
    resp = client.im.v1.message.patch(req)
    if not resp.success():
        log.warning("patch failed: %s %s", resp.code, resp.msg)
    return resp.success()


def close_prompt(item: Item, text: str):
    if item.prompt_msg_id and patch_card(item.prompt_msg_id, C.prompt_card(text)):
        return
    send_text(item.chat_id, text)


# —— 页面渲染 ——
def render_view(
    chat_id: str, view: str, page: int = 0, category: str = "", expanded_id: int = 0
) -> dict:
    if view == "categories":
        return C.categories_card(store.category_counts(CH, chat_id))
    if view == "archived":
        return C.archived_card(store.list_archived(CH, chat_id), page=page)
    if view == "stats":
        return C.stats_card(store.stats(CH, chat_id))
    cat_arg = category if category else None
    return C.list_card(
        store.list_open(CH, chat_id, category=cat_arg),
        page=page,
        category=category,
        expanded_id=expanded_id,
    )


# —— 调度 ——
def unlock(item_id: int):
    item = store.get(item_id)
    if not item or item.status != "asking" or not item.prompt_msg_id:
        return
    patch_card(
        item.prompt_msg_id,
        C.prompt_card(M.prompt(item) + "\n\n" + M.unlocked_hint(), item, unlocked=True),
    )


def schedule_unlock(item: Item, delay: float | None = None):
    t = threading.Timer(item.unlock_seconds if delay is None else delay, unlock, args=(item.id,))
    t.daemon = True
    t.start()


def _bili_cookies() -> dict | None:
    raw = store.kv_get("bili_cookies")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _prefetch_transcript(item: Item):
    """收下视频后，后台静默缓存逐字稿/字幕，不打扰用户。"""
    if item.platform == "B站":
        cookies = _bili_cookies()
        if not cookies:
            return
        text = bilibili.fetch_subtitle(item.url, cookies)
        if text:
            store.set_transcript(item.id, text)
            log.info("[bili] cached subtitle for item %s (%d chars)", item.id, len(text))
        return

    if not config.ENABLE_DIGEST or item.platform != "抖音" or not douyin.is_available():
        return
    res = douyin.fetch_transcript(item.url)
    if res.text:
        store.set_transcript(item.id, res.text)
        log.info("[douyin] cached transcript for item %s (%d chars)", item.id, len(res.text))
    elif res.auth_required:
        log.info("[douyin] auth required while caching item %s", item.id)
    elif res.error:
        log.info("[douyin] transcript unavailable for item %s: %s", item.id, res.error)


def _ensure_digest(item: Item) -> Item:
    """第 3 次及以上追问时，有真实字幕/逐字稿则用 LLM 压成 30 秒精华版。
    B 站自带公开 AI 字幕直接可用；抖音需开启 ENABLE_DIGEST。
    """
    if item.keep_count < config.REASON_REQUIRED_AFTER or item.summary or not llm.is_configured():
        return item
    if item.platform not in ("B站", "小红书") and not config.ENABLE_DIGEST:
        return item
    transcript = item.transcript
    if not transcript and item.platform == "B站":
        cookies = _bili_cookies()
        if cookies:
            text = bilibili.fetch_subtitle(item.url, cookies)
            if text:
                store.set_transcript(item.id, text)
                transcript = text
    elif not transcript and item.platform == "抖音" and douyin.is_available():
        res = douyin.fetch_transcript(item.url)
        if res.text:
            store.set_transcript(item.id, res.text)
            transcript = res.text
    if not transcript:
        return item
    digest = llm.compress_to_digest(item.title, transcript)
    if digest:
        store.set_summary(item.id, digest)
        return store.get(item.id) or item
    return item


_douyin_auth_lock = threading.Lock()


def _bind_douyin_sync(chat_id: str):
    """记住同步目标会话，并初始化增量水位线（只同步以后新收藏的，不炸历史）。"""
    store.kv_set("douyin_chat_id", chat_id)
    store.kv_set("douyin_auth_notified", "")
    if not store.kv_get("douyin_last_sync_us"):
        store.kv_set("douyin_last_sync_us", str(int(time.time() * 1_000_000)))


def sync_douyin_favorites(manual: bool = False, chat_id: str | None = None):
    if not douyin.is_available():
        if manual and chat_id:
            send_text(chat_id, "服务器还没装 douyin-open-cli，无法同步。")
        return
    target_chat = chat_id or store.kv_get("douyin_chat_id")
    if not target_chat:
        return
    if manual and chat_id:
        store.kv_set("douyin_chat_id", chat_id)

    last_us = int(store.kv_get("douyin_last_sync_us") or 0)
    # 回看 3 分钟重叠窗口，避免抖音后端索引延迟导致刚收藏的视频漏同步（靠 save_direct 去重）
    query_min_us = max(0, last_us - 180 * 1_000_000) if last_us > 0 else 0
    # 手动 /sync 时如果还没水位线，只拉最新 5 条试水；正常同步按每页 30 条自动翻页拉全
    count = 5 if (manual and last_us == 0) else 30
    res = douyin.fetch_favorites(min_time_us=query_min_us, count=count)
    if res.auth_required:
        if manual:
            send_text(target_chat, "抖音尚未授权或已过期，发 /douyin 扫码即可开启自动同步。")
        elif not store.kv_get("douyin_auth_notified"):
            store.kv_set("douyin_auth_notified", "1")
            send_text(target_chat, "⚠️ 抖音授权已过期，自动同步已暂停。发 /douyin 重新扫码即可恢复。")
        return
    if res.error:
        log.warning("[douyin] sync favorites failed: %s", res.error)
        if manual:
            send_text(target_chat, f"同步失败：{res.error}")
        return

    store.kv_set("douyin_auth_notified", "")
    now_us = int(time.time() * 1_000_000)
    max_ts = last_us
    cats = store.list_categories(CH, target_chat)
    added = 0
    for fav in res.items:
        if fav.collect_time_us > max_ts:
            max_ts = fav.collect_time_us
        item, dup = store.save_direct(CH, target_chat, fav.url, "抖音", fav.title)
        if dup:
            continue
        added += 1
        send_card(target_chat, C.saved_card(item, cats, header_title="📥 同步自抖音收藏夹"))
        _pool.submit(_prefetch_transcript, item)

    store.kv_set("douyin_last_sync_us", str(max(max_ts + 1, now_us)))
    if manual and added == 0:
        send_text(target_chat, "抖音收藏夹里暂时没有新增收藏。")
    elif added > 0:
        log.info("[douyin] synced %d new favorites", added)


def _start_douyin_login(chat_id: str):
    if not douyin.is_available():
        send_text(chat_id, "服务器还没装 douyin-open-cli，无法同步抖音收藏夹。")
        return
    if not _douyin_auth_lock.acquire(blocking=False):
        send_text(chat_id, "已经有一轮抖音扫码在进行中，扫刚才那张码就行。")
        return
    try:
        res = douyin.auth_begin()
        if not res.ok:
            send_text(chat_id, f"发起抖音授权失败：{res.error}")
            return
        if res.already_logged_in:
            _bind_douyin_sync(chat_id)
            send_text(chat_id, "✅ 抖音 CLI 当前已授权，已开启收藏夹自动同步。发 /sync 可立刻拉一次。")
            return
        sent_img = bool(res.qr_image_path and send_image_file(chat_id, res.qr_image_path))
        if sent_img:
            send_text(chat_id, "用手机抖音扫上面二维码授权（建议在电脑飞书打开扫），扫完等几秒自动生效。")
        elif res.verification_url:
            send_text(chat_id, f"点下面链接完成抖音授权（扫完等几秒自动生效）：\n{res.verification_url}")
        else:
            send_text(chat_id, "没拿到二维码，请检查飞书应用是否开通了 im:resource 图片上传权限。")
            return

        delay = res.retry_after
        for _ in range(40):
            time.sleep(delay)
            status, next_delay = douyin.auth_complete()
            if status == "ok":
                _bind_douyin_sync(chat_id)
                send_text(
                    chat_id,
                    "✅ 抖音授权成功！\n以后你在抖音里点的每一条新收藏，都会自动同步到这里开始倒计时。\n发 /sync 可以立刻手动同步一次。",
                )
                return
            if status == "failed":
                send_text(chat_id, "抖音授权未完成或已取消，需要时再发 /douyin 即可。")
                return
            delay = next_delay or 3
        send_text(chat_id, "二维码已超时，需要时再发 /douyin 重新获取。")
    finally:
        _douyin_auth_lock.release()


_bili_auth_lock = threading.Lock()


def _bind_bili_sync(chat_id: str):
    store.kv_set("bili_chat_id", chat_id)
    store.kv_set("bili_auth_notified", "")
    if not store.kv_get("bili_last_sync_s"):
        store.kv_set("bili_last_sync_s", str(int(time.time())))


def sync_bili_favorites(manual: bool = False, chat_id: str | None = None) -> int:
    cookies = _bili_cookies()
    target_chat = chat_id or store.kv_get("bili_chat_id")
    if not cookies:
        if manual and target_chat:
            send_text(target_chat, "B 站尚未授权，发 /bili 扫码即可开启收藏夹 & 稍后再看自动同步。")
        return 0
    if not target_chat:
        return 0
    if manual and chat_id:
        store.kv_set("bili_chat_id", chat_id)

    last_s = int(store.kv_get("bili_last_sync_s") or 0)
    query_min_s = max(0, last_s - 180) if last_s > 0 else 0
    res = bilibili.fetch_recent_saves(cookies, min_time_s=query_min_s, limit=20)
    if res.auth_required:
        if manual:
            send_text(target_chat, "B 站登录已过期，发 /bili 重新扫码即可恢复。")
        elif not store.kv_get("bili_auth_notified"):
            store.kv_set("bili_auth_notified", "1")
            send_text(target_chat, "⚠️ B 站登录已过期，自动同步已暂停。发 /bili 重新扫码即可恢复。")
        return 0
    if res.error:
        log.warning("[bili] sync failed: %s", res.error)
        if manual:
            send_text(target_chat, f"B 站同步失败：{res.error}")
        return 0

    store.kv_set("bili_auth_notified", "")
    now_s = int(time.time())
    max_ts = last_s
    cats = store.list_categories(CH, target_chat)
    added = 0
    for fav in res.items:
        if fav.saved_at > max_ts:
            max_ts = fav.saved_at
        item, dup = store.save_direct(CH, target_chat, fav.url, "B站", fav.title)
        if dup:
            continue
        added += 1
        send_card(target_chat, C.saved_card(item, cats, header_title=f"📥 同步自 B站{fav.source}"))
        _pool.submit(_prefetch_transcript, item)

    store.kv_set("bili_last_sync_s", str(max(max_ts, now_s)))
    if added > 0:
        log.info("[bili] synced %d new items", added)
    return added


def _start_bili_login(chat_id: str):
    if not _bili_auth_lock.acquire(blocking=False):
        send_text(chat_id, "已经有一轮 B 站扫码在进行中，扫刚才那张码就行。")
        return
    try:
        cookies = _bili_cookies()
        if bilibili.check_login(cookies):
            _bind_bili_sync(chat_id)
            send_text(chat_id, "✅ B 站当前已授权，已开启收藏夹 & 稍后再看自动同步。发 /sync 可立刻拉一次。")
            return
        res = bilibili.auth_begin()
        if not res.ok:
            send_text(chat_id, f"发起 B 站扫码失败：{res.error}")
            return
        if not send_image_file(chat_id, res.qr_image_path):
            send_text(chat_id, "二维码上传失败，请检查飞书 im:resource 权限。")
            return
        send_text(chat_id, "用 B 站 App 扫上面二维码登录（支持相册识图），扫完等几秒自动生效。")

        for _ in range(60):
            time.sleep(2)
            status, new_cookies = bilibili.auth_poll(res.qrcode_key)
            if status == "ok" and new_cookies:
                store.kv_set("bili_cookies", json.dumps(new_cookies))
                _bind_bili_sync(chat_id)
                send_text(
                    chat_id,
                    "✅ B 站授权成功！\n以后你在 B 站点的「收藏」和「稍后再看」每分钟都会自动同步到这里，后台自动缓存 AI 字幕，拖到第 3 次时直接给你 30 秒精华版！",
                )
                return
            if status == "expired":
                send_text(chat_id, "B 站二维码已过期，需要时再发 /bili 即可。")
                return
            if status == "failed":
                send_text(chat_id, "B 站授权失败，请稍后重试 /bili。")
                return
        send_text(chat_id, "B 站二维码已超时，需要时再发 /bili 重新获取。")
    finally:
        _bili_auth_lock.release()


def _xhs_cookies() -> dict | None:
    raw = store.kv_get("xhs_cookies")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _xhs_seen_ids() -> set[str]:
    raw = store.kv_get("xhs_seen_ids")
    if not raw:
        return set()
    try:
        return set(json.loads(raw))
    except Exception:
        return set()


def _save_xhs_seen_ids(ids: set[str]):
    # 最多保留最近 500 个已见 ID
    store.kv_set("xhs_seen_ids", json.dumps(list(ids)[-500:]))


_xhs_auth_lock = threading.Lock()


def _init_xhs_baseline(cookies: dict):
    """首次授权小红书时记录已有收藏 ID 作为基线，不把旧收藏全倒进来炸飞书。"""
    if store.kv_get("xhs_baseline_done"):
        return
    res = xhs.fetch_favorites(cookies, limit=20)
    if not res.error and not res.auth_required:
        seen = _xhs_seen_ids()
        seen.update(n.note_id for n in res.notes)
        _save_xhs_seen_ids(seen)
        store.kv_set("xhs_baseline_done", "1")


def sync_xhs_favorites(chat_id: str):
    """按需手动同步小红书收藏（不做定时轮询，避免风控）。"""
    cookies = _xhs_cookies()
    if not cookies:
        send_text(chat_id, "小红书尚未授权。可在「🧰 更多 → ⚙️ 账号授权」扫码，或发 /xhs_cookie 粘贴网页 Cookie。")
        return
    res = xhs.fetch_favorites(cookies, limit=15)
    if res.auth_required:
        send_text(chat_id, "小红书登录已过期，发 /xhs 重新扫码或发 /xhs_cookie 更新 Cookie。")
        return
    if res.error:
        send_text(chat_id, f"小红书同步失败：{res.error}")
        return

    seen = _xhs_seen_ids()
    cats = store.list_categories(CH, chat_id)
    added = 0
    for note in reversed(res.notes):
        if note.note_id in seen:
            continue
        seen.add(note.note_id)
        item, dup = store.save_direct(CH, chat_id, note.url, "小红书", note.title)
        if dup:
            continue
        added += 1
        send_card(chat_id, C.saved_card(item, cats, header_title="📥 同步自小红书收藏"))
        # 后台顺手拉取图文正文（如开启摘要或后续需要）
        if note.xsec_token:
            _pool.submit(_prefetch_xhs_note, item, note.note_id, note.xsec_token, cookies)
    _save_xhs_seen_ids(seen)
    if added == 0:
        send_text(chat_id, "小红书收藏夹里暂时没有新增收藏。")
    else:
        log.info("[xhs] synced %d new notes", added)


def _prefetch_xhs_note(item: Item, note_id: str, xsec_token: str, cookies: dict):
    text = xhs.fetch_note_text(note_id, xsec_token, cookies)
    if text:
        store.set_transcript(item.id, text)
        log.info("[xhs] cached note text for item %s (%d chars)", item.id, len(text))


def _start_xhs_login(chat_id: str):
    if not xhs.is_available():
        send_text(chat_id, "服务器还没装 xiaohongshu-cli。")
        return
    if not _xhs_auth_lock.acquire(blocking=False):
        send_text(chat_id, "已经有一轮小红书扫码在进行中，扫刚才那张码就行。")
        return
    try:
        if xhs.check_login(_xhs_cookies()):
            send_text(chat_id, "✅ 小红书当前已授权！点「🧰 更多 → 📕 同步小红书」或发 /sync_xhs 即可按需同步。")
            return
        sess = xhs.auth_begin()
        if not sess.ok:
            send_text(
                chat_id,
                f"发起小红书扫码失败：{sess.error}\n也可以直接发 `/xhs_cookie a1=...; web_session=...` 粘贴浏览器 Cookie。",
            )
            return
        if not send_image_file(chat_id, sess.qr_image_path):
            send_text(chat_id, "二维码上传失败，请检查飞书 im:resource 权限。")
            return
        send_text(chat_id, "用小红书 App 扫上面二维码登录，扫完等几秒自动生效。")

        for _ in range(60):
            time.sleep(2)
            status, new_cookies = xhs.auth_poll(sess)
            if status == "ok" and new_cookies:
                store.kv_set("xhs_cookies", json.dumps(new_cookies))
                _init_xhs_baseline(new_cookies)
                send_text(
                    chat_id,
                    "✅ 小红书授权成功！\n为防风控不做自动轮询，以后在小红书点完 ⭐ 后，点底部「🧰 更多 → 📕 同步小红书」或发 /sync_xhs 即可一键同步新增收藏。",
                )
                return
            if status == "failed":
                send_text(
                    chat_id,
                    "小红书扫码未完成或触发验证。你也可以在电脑浏览器复制 Cookie 后发 `/xhs_cookie a1=...; web_session=...`。",
                )
                return
        send_text(chat_id, "小红书二维码已超时，需要时再发 /xhs 即可。")
    finally:
        _xhs_auth_lock.release()


def _save_xhs_cookie_cmd(chat_id: str, raw_cookie: str):
    cookies = xhs.parse_cookie_str(raw_cookie)
    if not cookies.get("web_session"):
        send_text(chat_id, "格式不对，请发送：`/xhs_cookie a1=xxx; web_session=xxx`")
        return
    if not xhs.check_login(cookies):
        send_text(chat_id, "这个 Cookie 无效或已过期，请重新从小红书网页版复制。")
        return
    store.kv_set("xhs_cookies", json.dumps(cookies))
    _init_xhs_baseline(cookies)
    send_text(chat_id, "✅ 小红书 Cookie 已生效！（建议顺手撤回上面那条带 Cookie 的消息）\n以后点「🧰 更多 → 📕 同步小红书」或发 /sync_xhs 即可同步新增收藏。")


def _send_accounts_card(chat_id: str):
    dy_ok = bool(store.kv_get("douyin_chat_id")) and not bool(store.kv_get("douyin_auth_notified"))
    bili_ok = bool(_bili_cookies()) and not bool(store.kv_get("bili_auth_notified"))
    xhs_ok = bool(_xhs_cookies())
    send_card(chat_id, C.accounts_card(dy_ok, bili_ok, xhs_ok))


def sync_all_manual(chat_id: str):
    sync_douyin_favorites(manual=True, chat_id=chat_id)
    if _bili_cookies():
        added = sync_bili_favorites(manual=True, chat_id=chat_id)
        if added == 0:
            send_text(chat_id, "B 站收藏夹和稍后再看里暂时没有新增。")


def tick():
    for item in store.due_items(CH):
        item = _ensure_digest(item)
        mid = send_card(item.chat_id, C.prompt_card(M.prompt(item), item, unlocked=False))
        if not mid:
            continue
        store.mark_asking(item.id, mid)
        schedule_unlock(item)
    for item in store.overdue_asks(CH):
        item = store.expire(item.id)
        close_prompt(item, M.expired(item))


def scheduler_loop():
    for item in store.asking_items(CH):
        schedule_unlock(item, delay=1)
    last_dy_sync = 0.0
    last_bili_sync = 0.0
    while True:
        try:
            tick()
            now = time.time()
            if now - last_dy_sync >= config.DOUYIN_SYNC_SECONDS:
                last_dy_sync = now
                sync_douyin_favorites(manual=False)
            if now - last_bili_sync >= config.BILI_SYNC_SECONDS:
                last_bili_sync = now
                sync_bili_favorites(manual=False)
        except Exception:
            log.exception("tick failed")
        time.sleep(config.TICK_SECONDS)


# —— 事件 ——
_seen: "OrderedDict[str, None]" = OrderedDict()  # 飞书可能重复投递，按 message_id 去重


def _handle_message_bg(msg, open_id: str | None):
    if open_id and msg.chat_type == "p2p":
        store.bind_user(CH, open_id, msg.chat_id)

    if msg.message_type != "text":
        send_text(msg.chat_id, M.no_link())
        return
    text = json.loads(msg.content).get("text", "")
    text = " ".join(w for w in text.split() if not w.startswith("@_user_"))  # 群里 @机器人 的占位符
    r = handle_text(store, CH, msg.chat_id, text)
    if r.kept_item:
        close_prompt(r.kept_item, r.text)
        send_text(msg.chat_id, "记下了。")
    elif r.saved_item:
        cats = store.list_categories(CH, msg.chat_id)
        send_card(msg.chat_id, C.saved_card(r.saved_item, cats))
        _pool.submit(_prefetch_transcript, r.saved_item)
    elif r.special == "douyin_auth":
        _pool.submit(_start_douyin_login, msg.chat_id)
    elif r.special == "bili_auth":
        _pool.submit(_start_bili_login, msg.chat_id)
    elif r.special == "xhs_auth":
        _pool.submit(_start_xhs_login, msg.chat_id)
    elif r.special == "xhs_cookie":
        _pool.submit(_save_xhs_cookie_cmd, msg.chat_id, r.text)
    elif r.special == "sync_xhs":
        _pool.submit(sync_xhs_favorites, msg.chat_id)
    elif r.special == "accounts":
        _pool.submit(_send_accounts_card, msg.chat_id)
    elif r.special == "sync_all":
        _pool.submit(sync_all_manual, msg.chat_id)
    elif r.view:
        send_card(msg.chat_id, render_view(msg.chat_id, r.view))
    else:
        send_text(msg.chat_id, r.text)


def on_message(data: P2ImMessageReceiveV1) -> None:
    msg = data.event.message
    if msg.message_id in _seen:
        return
    _seen[msg.message_id] = None
    if len(_seen) > 1000:
        _seen.popitem(last=False)

    sender = data.event.sender
    open_id = sender.sender_id.open_id if sender and sender.sender_id else None
    # 异步执行 HTTP 回复，让 WebSocket 立刻回 ACK，不阻塞后续事件
    _pool.submit(_handle_message_bg, msg, open_id)


def _handle_menu_bg(open_id: str, view: str):
    chat_id = store.chat_for_user(CH, open_id)
    if chat_id:
        send_card(chat_id, render_view(chat_id, view))
        return
    # 还没发过消息就直接点底部菜单：用 open_id 发，顺便记住 chat_id
    res = _send_raw(open_id, "open_id", "interactive", render_view("", view))
    if res and res.chat_id:
        store.bind_user(CH, open_id, res.chat_id)


def _handle_menu_special_bg(open_id: str, special: str):
    chat_id = store.chat_for_user(CH, open_id)
    if not chat_id:
        res = _send_raw(open_id, "open_id", "text", {"text": "正在处理…"})
        if not (res and res.chat_id):
            return
        chat_id = res.chat_id
        store.bind_user(CH, open_id, chat_id)
    if special == "sync_xhs":
        sync_xhs_favorites(chat_id)
    elif special == "sync_all":
        sync_all_manual(chat_id)
    elif special == "accounts":
        _send_accounts_card(chat_id)


def on_bot_menu(data: P2ApplicationBotMenuV6) -> None:
    key = data.event.event_key or ""
    op = data.event.operator
    open_id = op.operator_id.open_id if op and op.operator_id else None
    if not open_id:
        return
    if key in MENU_VIEW_MAP:
        _pool.submit(_handle_menu_bg, open_id, MENU_VIEW_MAP[key])
    elif key in MENU_SPECIAL_MAP:
        _pool.submit(_handle_menu_special_bg, open_id, MENU_SPECIAL_MAP[key])
    else:
        log.info("unknown bot menu key: %s", key)


def _card_resp(card: dict | None = None, toast: str | None = None, toast_type: str = "success"):
    resp: dict = {}
    if toast:
        resp["toast"] = {"type": toast_type, "content": toast}
    if card:
        resp["card"] = {"type": "raw", "data": card}
    return P2CardActionTriggerResponse(resp)


def on_card_action(data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
    t0 = time.perf_counter()
    res = _dispatch_card_action(data)
    action = (data.event.action.value or {}).get("action", "")
    log.info("[perf] card_action %s -> %.1fms", action, (time.perf_counter() - t0) * 1000)
    return res


def _dispatch_card_action(data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
    v = data.event.action.value or {}
    chat_id = data.event.context.open_chat_id
    if data.event.operator and data.event.operator.open_id and chat_id:
        store.bind_user(CH, data.event.operator.open_id, chat_id)

    action = v.get("action", "")

    # —— 账号授权快捷按钮 ——
    if action == "auth_douyin":
        _pool.submit(_start_douyin_login, chat_id)
        return _card_resp(toast="正在生成抖音授权码…", toast_type="info")
    if action == "auth_bili":
        _pool.submit(_start_bili_login, chat_id)
        return _card_resp(toast="正在生成 B 站二维码…", toast_type="info")
    if action == "auth_xhs":
        _pool.submit(_start_xhs_login, chat_id)
        return _card_resp(toast="正在生成小红书二维码…", toast_type="info")

    # —— 导航 & 翻页 & 展开 ——
    if action == "nav":
        return _card_resp(card=render_view(chat_id, v.get("view", "list")))
    if action == "list_page":
        return _card_resp(card=render_view(chat_id, "list", int(v.get("page", 0)), v.get("cat", "")))
    if action == "list_expand":
        return _card_resp(
            card=render_view(
                chat_id, "list", int(v.get("page", 0)), v.get("cat", ""), expanded_id=int(v.get("item_id", 0))
            )
        )
    if action == "arch_page":
        return _card_resp(card=render_view(chat_id, "archived", int(v.get("page", 0))))

    # —— 分类 ——
    if action == "saved_cat":
        item = store.set_category(int(v.get("item_id", 0)), chat_id, v.get("cat", "") or None)
        if not item:
            return _card_resp(toast="找不到这条收藏", toast_type="warning")
        cats = store.list_categories(CH, chat_id)
        return _card_resp(card=C.saved_card(item, cats), toast=f"已归类：{item.category}")

    if action == "pick_cat":
        item = store.get(int(v.get("item_id", 0)))
        if not item or item.chat_id != chat_id:
            return _card_resp(
                card=render_view(chat_id, "list", int(v.get("page", 0)), v.get("cat", "")),
                toast="这条收藏已经不在列表里了",
                toast_type="info",
            )
        cats = store.list_categories(CH, chat_id)
        return _card_resp(
            card=C.pick_category_card(item, cats, int(v.get("page", 0)), v.get("cat", ""))
        )

    if action == "set_cat":
        new_cat = v.get("new_cat", "") or None
        item = store.set_category(int(v.get("item_id", 0)), chat_id, new_cat)
        toast = f"已归类：{new_cat}" if (item and new_cat) else "已取消分类"
        return _card_resp(
            card=render_view(chat_id, "list", int(v.get("page", 0)), v.get("cat", "")),
            toast=toast,
        )

    # —— 列表里的快捷操作（看完 / 不要） ——
    if action in ("list_done", "list_drop"):
        act = "done" if action == "list_done" else "drop"
        out = decide(store, int(v.get("item_id", 0)), chat_id, act, allow_active=True)
        if out.item and out.item.prompt_msg_id:
            threading.Thread(target=close_prompt, args=(out.item, out.text), daemon=True).start()
        toast = "已归档" if act == "done" else "已扔掉"
        return _card_resp(
            card=render_view(chat_id, "list", int(v.get("page", 0)), v.get("cat", "")),
            toast=toast if out.item else out.text,
            toast_type="success" if out.item else "info",
        )

    # —— 追问卡片按钮（看完 / 不要 / 留下） ——
    out = decide(store, int(v.get("item_id", 0)), chat_id, action)
    if out.ask_reason:
        threading.Thread(target=send_text, args=(chat_id, out.text), daemon=True).start()
        return _card_resp(toast="写一句理由给我", toast_type="info")
    if out.final:
        return _card_resp(card=C.prompt_card(out.text), toast="好")
    return _card_resp()


def main():
    global client
    if not (config.FEISHU_APP_ID and config.FEISHU_APP_SECRET):
        raise SystemExit("缺少 FEISHU_APP_ID / FEISHU_APP_SECRET，请在 .env 里配置")
    _enable_http_keepalive()
    client = (
        lark.Client.builder()
        .app_id(config.FEISHU_APP_ID)
        .app_secret(config.FEISHU_APP_SECRET)
        .log_level(lark.LogLevel.INFO)
        .build()
    )
    # 启动时预热一次 token + TLS 连接，避免第一次点击变慢
    try:
        t0 = time.perf_counter()
        TokenManager.get_self_tenant_token(client._config)
        log.info("[perf] warmup token + TLS -> %.0fms", (time.perf_counter() - t0) * 1000)
    except Exception as e:
        log.warning("warmup failed: %s", e)
    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_application_bot_menu_v6(on_bot_menu)
        .register_p2_card_action_trigger(on_card_action)
        .build()
    )
    threading.Thread(target=scheduler_loop, daemon=True).start()
    ws = lark.ws.Client(
        config.FEISHU_APP_ID,
        config.FEISHU_APP_SECRET,
        event_handler=handler,
        log_level=lark.LogLevel.INFO,
    )
    log.info("飞书机器人启动中…")
    ws.start()
