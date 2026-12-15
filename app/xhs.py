"""小红书集成（基于 xiaohongshu-cli，零轮询防风控）：扫码/Cookie 登录、按需拉取新增收藏与图文正文。"""
import logging
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import segno

log = logging.getLogger("xhs")


def is_available() -> bool:
    try:
        import xhs_cli  # noqa: F401
        return True
    except ImportError:
        return False


def parse_cookie_str(raw: str) -> dict[str, str]:
    """把浏览器复制的 `a1=xxx; web_session=yyy` 拆成 dict。"""
    out: dict[str, str] = {}
    for part in (raw or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and v:
                out[k] = v
    return out


def _is_guest_info(info: dict | None) -> bool:
    return not isinstance(info, dict) or bool(info.get("guest"))


def check_login(cookies: dict | None) -> str | None:
    """检查登录态，有效（且非游客态）返回 user_id，无效返回 None。"""
    if not (cookies and cookies.get("web_session") and is_available()):
        return None
    try:
        from xhs_cli.client import XhsClient
        from xhs_cli.command_normalizers import resolve_current_user_id

        with XhsClient(dict(cookies), request_delay=0) as client:
            info = client.get_self_info()
            if _is_guest_info(info):
                return None
            uid = resolve_current_user_id(info)
            return uid or None
    except Exception as e:
        log.info("xhs check_login failed: %s", e)
        return None


# —— 1. 纯 HTTP 扫码登录 ——
@dataclass
class XhsLoginSession:
    ok: bool
    qr_image_path: str = ""
    qr_url: str = ""
    qr_id: str = ""
    code: str = ""
    a1: str = ""
    webid: str = ""
    tmp_cookies: dict | None = None
    error: str = ""


def auth_begin() -> XhsLoginSession:
    if not is_available():
        return XhsLoginSession(ok=False, error="xiaohongshu-cli 未安装")
    try:
        from xhs_cli.client import XhsClient
        from xhs_cli.qr_login import _apply_session_cookies, _generate_a1, _generate_webid

        a1 = _generate_a1()
        webid = _generate_webid()
        tmp_cookies = {"a1": a1, "webId": webid}
        with XhsClient(tmp_cookies, request_delay=0) as client:
            try:
                act = client.login_activate()
                _apply_session_cookies(client, act)
            except Exception:
                pass
            qr = client.create_qr_login()
            qr_url = qr["url"]
            path = str(Path(tempfile.gettempdir()) / f"xhs-login-{int(time.time())}.png")
            segno.make(qr_url).save(path, scale=8, border=4)
            return XhsLoginSession(
                ok=True,
                qr_image_path=path,
                qr_url=qr_url,
                qr_id=qr["qr_id"],
                code=qr["code"],
                a1=a1,
                webid=webid,
                tmp_cookies=dict(client.cookies),
            )
    except Exception as e:
        return XhsLoginSession(ok=False, error=str(e))


def auth_poll(sess: XhsLoginSession) -> tuple[str, dict | None]:
    """返回 (status, cookies)，status 为 'ok' | 'pending' | 'failed'。"""
    try:
        from xhs_cli.client import XhsClient
        from xhs_cli.qr_login import (
            QR_CONFIRMED,
            _apply_session_cookies,
            _build_saved_cookies,
            _complete_confirmed_session,
            _resolved_user_id,
        )

        with XhsClient(dict(sess.tmp_cookies or {}), request_delay=0) as client:
            status_data = client.check_qr_status(sess.qr_id, sess.code)
            code_status = status_data.get("codeStatus", -1)
            if code_status == QR_CONFIRMED:
                _apply_session_cookies(client, status_data)
                confirmed_uid = _resolved_user_id(status_data)
                try:
                    comp = _complete_confirmed_session(client, sess.qr_id, sess.code, confirmed_uid)
                    saved = _build_saved_cookies(sess.a1, sess.webid, comp)
                except Exception as e:
                    log.warning("xhs complete_confirmed_session fallback: %s", e)
                    saved = _build_saved_cookies(sess.a1, sess.webid, status_data)
                # 补齐 client.cookies 中服务端下发的会话字段
                for k in ("web_session", "web_session_sec", "id_token", "a1", "webId"):
                    if client.cookies.get(k) and not saved.get(k):
                        saved[k] = str(client.cookies[k])
                # 必须验证不是小红书反爬降级的游客态（guest: True）
                if saved.get("web_session") and check_login(saved):
                    return "ok", saved
                return "failed", None
            if code_status in (0, 1):
                return "pending", None
            return "failed", None
    except Exception as e:
        log.warning("xhs auth_poll error: %s", e)
        return "pending", None


# —— 2. 按需拉取收藏笔记 + 图文正文 ——
@dataclass
class XhsNote:
    note_id: str
    title: str
    url: str
    xsec_token: str = ""


@dataclass
class XhsFavResult:
    notes: list[XhsNote]
    auth_required: bool = False
    error: str | None = None


def _parse_note(raw: dict) -> XhsNote | None:
    nid = str(raw.get("note_id") or raw.get("id") or "").strip()
    if not nid:
        return None
    title = re.sub(
        r"\s+", " ", str(raw.get("display_title") or raw.get("title") or "")
    ).strip() or f"小红书笔记 {nid[-6:]}"
    token = str(raw.get("xsec_token") or "").strip()
    url = f"https://www.xiaohongshu.com/explore/{nid}"
    return XhsNote(note_id=nid, title=title[:40], url=url, xsec_token=token)


def fetch_favorites(cookies: dict | None, limit: int = 15) -> XhsFavResult:
    """只拉最新一页收藏（最多 limit 条），不做轮询、不翻页，降低风控风险。"""
    if not is_available():
        return XhsFavResult(notes=[], error="xiaohongshu-cli 未安装")
    if not (cookies and cookies.get("web_session")):
        return XhsFavResult(notes=[], auth_required=True, error="NOT_LOGGED_IN")
    try:
        from xhs_cli.client import XhsClient
        from xhs_cli.command_normalizers import normalize_paged_notes, resolve_current_user_id
        from xhs_cli.exceptions import NeedVerifyError, SessionExpiredError

        with XhsClient(dict(cookies), request_delay=0.5) as client:
            info = client.get_self_info()
            if _is_guest_info(info):
                return XhsFavResult(notes=[], auth_required=True, error="GUEST_SESSION")
            uid = resolve_current_user_id(info)
            if not uid:
                return XhsFavResult(notes=[], auth_required=True, error="AUTH_EXPIRED")
            data = client.get_user_favorites(uid, cursor="")
            page = normalize_paged_notes(data)
            notes = [n for r in (page.get("notes") or [])[:limit] if (n := _parse_note(r))]
            return XhsFavResult(notes=notes)
    except Exception as e:
        msg = str(e)
        name = type(e).__name__
        if "Session" in name or "Auth" in name or "Login" in name or "-100" in msg:
            return XhsFavResult(notes=[], auth_required=True, error=msg)
        if "Verify" in name or "captcha" in msg.lower():
            return XhsFavResult(notes=[], error="触发小红书安全验证，请稍后再试或重新发 /xhs_cookie 更新 Cookie")
        return XhsFavResult(notes=[], error=msg)


def fetch_note_text(note_id: str, xsec_token: str, cookies: dict | None) -> str | None:
    """拉取小红书图文笔记正文（供 DeepSeek 第 3 次追问压成 30 秒精华版）。"""
    if not (cookies and cookies.get("web_session") and is_available() and note_id):
        return None
    try:
        from xhs_cli.client import XhsClient

        with XhsClient(dict(cookies), request_delay=0.5) as client:
            detail = client.get_note_detail(note_id, xsec_token=xsec_token or "")
            items = detail.get("items") if isinstance(detail, dict) else None
            card = (items[0].get("note_card") if items else detail.get("note_card")) or {}
            title = str(card.get("title") or "").strip()
            desc = str(card.get("desc") or "").strip()
            text = f"{title}\n\n{desc}".strip() if desc else ""
            return text or None
    except Exception as e:
        log.info("xhs fetch_note_text failed (%s): %s", note_id, e)
        return None
