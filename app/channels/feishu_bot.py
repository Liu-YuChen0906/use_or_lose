"""飞书渠道：长连接（WebSocket）模式，本机直接跑，不需要公网回调地址。

线程模型：
- 主线程：飞书长连接，接收消息 & 卡片按钮回调
- 后台线程：调度器，每 TICK_SECONDS 扫一次到期 / 超时
- Timer 线程：延迟解锁「留下」按钮
"""
import json
import logging
import threading
import time
from collections import OrderedDict

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateMessageRequest,
    CreateMessageRequestBody,
    P2ImMessageReceiveV1,
    PatchMessageRequest,
    PatchMessageRequestBody,
)
from lark_oapi.event.callback.model.p2_card_action_trigger import (
    P2CardActionTrigger,
    P2CardActionTriggerResponse,
)

from .. import config
from .. import messages as M
from ..service import decide, handle_text
from ..store import Item, Store

CH = "feishu"
log = logging.getLogger(CH)
store = Store()
client: lark.Client | None = None


# —— 卡片 ——
def _btn(text: str, type_: str, **extra) -> dict:
    return {"tag": "button", "text": {"tag": "plain_text", "content": text}, "type": type_, **extra}


def build_card(text: str, item: Item | None = None, unlocked: bool = False) -> dict:
    elements: list[dict] = [{"tag": "div", "text": {"tag": "plain_text", "content": text}}]
    if item:
        actions = [
            _btn("🔗 打开看看", "default", url=item.url),
            _btn("✅ 看完了", "primary", value={"action": "done", "item_id": item.id}),
            _btn("🗑 不要了", "danger", value={"action": "drop", "item_id": item.id}),
        ]
        if unlocked:
            actions.append(_btn("📌 留下", "default", value={"action": "keep", "item_id": item.id}))
        elements.append({"tag": "action", "actions": actions})
    return {"config": {"wide_screen_mode": True, "update_multi": True}, "elements": elements}


# —— 发送 / 更新 ——
def send(chat_id: str, msg_type: str, content: dict) -> str | None:
    req = (
        CreateMessageRequest.builder()
        .receive_id_type("chat_id")
        .request_body(
            CreateMessageRequestBody.builder()
            .receive_id(chat_id)
            .msg_type(msg_type)
            .content(json.dumps(content, ensure_ascii=False))
            .build()
        )
        .build()
    )
    resp = client.im.v1.message.create(req)
    if not resp.success():
        log.warning("send failed: %s %s", resp.code, resp.msg)
        return None
    return resp.data.message_id


def send_text(chat_id: str, text: str):
    send(chat_id, "text", {"text": text})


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
    if item.prompt_msg_id and patch_card(item.prompt_msg_id, build_card(text)):
        return
    send_text(item.chat_id, text)


# —— 调度 ——
def unlock(item_id: int):
    item = store.get(item_id)
    if not item or item.status != "asking" or not item.prompt_msg_id:
        return
    patch_card(
        item.prompt_msg_id,
        build_card(M.prompt(item) + "\n\n" + M.unlocked_hint(), item, unlocked=True),
    )


def schedule_unlock(item: Item, delay: float | None = None):
    t = threading.Timer(item.unlock_seconds if delay is None else delay, unlock, args=(item.id,))
    t.daemon = True
    t.start()


def tick():
    for item in store.due_items(CH):
        mid = send(item.chat_id, "interactive", build_card(M.prompt(item), item, unlocked=False))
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
    while True:
        try:
            tick()
        except Exception:
            log.exception("tick failed")
        time.sleep(config.TICK_SECONDS)


# —— 事件 ——
_seen: "OrderedDict[str, None]" = OrderedDict()  # 飞书可能重复投递，按 message_id 去重


def on_message(data: P2ImMessageReceiveV1) -> None:
    msg = data.event.message
    if msg.message_id in _seen:
        return
    _seen[msg.message_id] = None
    if len(_seen) > 1000:
        _seen.popitem(last=False)

    if msg.message_type != "text":
        send_text(msg.chat_id, M.no_link())
        return
    text = json.loads(msg.content).get("text", "")
    text = " ".join(w for w in text.split() if not w.startswith("@_user_"))  # 群里 @机器人 的占位符
    r = handle_text(store, CH, msg.chat_id, text)
    if r.kept_item:
        close_prompt(r.kept_item, r.text)
        send_text(msg.chat_id, "记下了。")
    else:
        send_text(msg.chat_id, r.text)


def on_card_action(data: P2CardActionTrigger) -> P2CardActionTriggerResponse:
    v = data.event.action.value or {}
    chat_id = data.event.context.open_chat_id
    out = decide(store, int(v.get("item_id", 0)), chat_id, v.get("action", ""))
    resp: dict = {}
    if out.ask_reason:
        resp["toast"] = {"type": "info", "content": "写一句理由给我"}
        threading.Thread(target=send_text, args=(chat_id, out.text), daemon=True).start()
    elif out.final:
        resp["toast"] = {"type": "success", "content": "好"}
        resp["card"] = {"type": "raw", "data": build_card(out.text)}
    return P2CardActionTriggerResponse(resp)


def main():
    global client
    if not (config.FEISHU_APP_ID and config.FEISHU_APP_SECRET):
        raise SystemExit("缺少 FEISHU_APP_ID / FEISHU_APP_SECRET，请在 .env 里配置")
    client = (
        lark.Client.builder()
        .app_id(config.FEISHU_APP_ID)
        .app_secret(config.FEISHU_APP_SECRET)
        .log_level(lark.LogLevel.INFO)
        .build()
    )
    handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message)
        .register_p2_card_action_trigger(on_card_action)
        .build()
    )
    threading.Thread(target=scheduler_loop, daemon=True).start()
    ws = lark.ws.Client(
        config.FEISHU_APP_ID, config.FEISHU_APP_SECRET,
        event_handler=handler, log_level=lark.LogLevel.INFO,
    )
    log.info("飞书机器人启动中…")
    ws.start()
