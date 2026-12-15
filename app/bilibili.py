"""B 站集成（纯 HTTPS API，零重型依赖）：扫码登录、收藏夹 & 稍后再看增量同步、官方/AI 字幕抓取。"""
import hashlib
import logging
import re
import tempfile
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

import requests
import segno

log = logging.getLogger("bilibili")

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
_HEADERS = {"User-Agent": _UA, "Referer": "https://www.bilibili.com/"}
_BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")

# B 站 WBI 签名重排表（公开规范）
_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

_wbi_cache: tuple[str, float] = ("", 0.0)


def _session(cookies: dict | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update(_HEADERS)
    if cookies:
        s.cookies.update(cookies)
    return s


# —— 1. 扫码登录 ——
@dataclass
class BiliLoginBegin:
    ok: bool
    qrcode_key: str = ""
    qr_image_path: str = ""
    url: str = ""
    error: str = ""


def auth_begin() -> BiliLoginBegin:
    try:
        r = _session().get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/generate", timeout=10
        ).json()
        if r.get("code") != 0:
            return BiliLoginBegin(ok=False, error=str(r.get("message") or r.get("code")))
        data = r["data"]
        url, key = data["url"], data["qrcode_key"]
        path = str(Path(tempfile.gettempdir()) / f"bili-login-{int(time.time())}.png")
        segno.make(url).save(path, scale=8, border=4)
        return BiliLoginBegin(ok=True, qrcode_key=key, qr_image_path=path, url=url)
    except Exception as e:
        return BiliLoginBegin(ok=False, error=str(e))


def auth_poll(qrcode_key: str) -> tuple[str, dict | None]:
    """返回 (status, cookies)，status 为 'ok' | 'pending' | 'expired' | 'failed'。"""
    s = _session()
    try:
        r = s.get(
            "https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": qrcode_key},
            timeout=10,
        ).json()
    except Exception as e:
        log.warning("bili poll error: %s", e)
        return "pending", None
    data = r.get("data") or {}
    code = data.get("code")
    if code == 0:
        cookies = {k: v for k, v in s.cookies.items() if k in ("SESSDATA", "bili_jct", "DedeUserID")}
        if data.get("refresh_token"):
            cookies["refresh_token"] = data["refresh_token"]
        return ("ok", cookies) if cookies.get("SESSDATA") else ("failed", None)
    if code in (86101, 86090):
        return "pending", None
    if code == 86038:
        return "expired", None
    return "failed", None


def check_login(cookies: dict | None) -> bool:
    if not (cookies and cookies.get("SESSDATA")):
        return False
    try:
        r = _session(cookies).get("https://api.bilibili.com/x/web-interface/nav", timeout=8).json()
        return bool(r.get("code") == 0 and (r.get("data") or {}).get("isLogin"))
    except Exception:
        return False


# —— 2. 收藏夹 & 稍后再看增量同步 ——
@dataclass
class BiliItem:
    bvid: str
    title: str
    url: str
    saved_at: int  # Unix 秒
    source: str    # "收藏夹" 或 "稍后再看"


@dataclass
class BiliSyncResult:
    items: list[BiliItem]
    auth_required: bool = False
    error: str | None = None


def fetch_recent_saves(cookies: dict | None, min_time_s: int = 0, limit: int = 20) -> BiliSyncResult:
    """增量拉取 B 站收藏夹 + 稍后再看。"""
    if not (cookies and cookies.get("SESSDATA") and cookies.get("DedeUserID")):
        return BiliSyncResult(items=[], auth_required=True, error="NOT_LOGGED_IN")
    s = _session(cookies)
    uid = cookies["DedeUserID"]
    found: dict[str, BiliItem] = {}

    try:
        # 2.1 拉取创建的收藏夹（最多前 5 个，覆盖默认 + 常用分类夹）
        f_resp = s.get(
            "https://api.bilibili.com/x/v3/fav/folder/created/list-all",
            params={"up_mid": uid},
            timeout=10,
        ).json()
        if f_resp.get("code") == -101:
            return BiliSyncResult(items=[], auth_required=True, error="AUTH_EXPIRED")
        folders = (f_resp.get("data") or {}).get("list") or []
        for folder in folders[:5]:
            mid = folder.get("id")
            if not mid:
                continue
            r = s.get(
                "https://api.bilibili.com/x/v3/fav/resource/list",
                params={"media_id": mid, "pn": 1, "ps": min(limit, 20), "platform": "web"},
                timeout=10,
            ).json()
            for m in (r.get("data") or {}).get("medias") or []:
                bvid = str(m.get("bvid") or "").strip()
                fav_time = int(m.get("fav_time") or 0)
                if not bvid or (min_time_s > 0 and fav_time <= min_time_s):
                    continue
                title = re.sub(r"\s+", " ", str(m.get("title") or "")).strip() or bvid
                if title == "已失效视频":
                    continue
                found[bvid] = BiliItem(
                    bvid=bvid,
                    title=title[:40],
                    url=f"https://www.bilibili.com/video/{bvid}",
                    saved_at=fav_time,
                    source="收藏夹",
                )

        # 2.2 拉取「稍后再看」
        tv = s.get("https://api.bilibili.com/x/v2/history/toview/web", timeout=10).json()
        if tv.get("code") == -101:
            return BiliSyncResult(items=[], auth_required=True, error="AUTH_EXPIRED")
        for m in ((tv.get("data") or {}).get("list") or [])[:limit]:
            bvid = str(m.get("bvid") or "").strip()
            add_at = int(m.get("add_at") or 0)
            if not bvid or (min_time_s > 0 and add_at <= min_time_s):
                continue
            title = re.sub(r"\s+", " ", str(m.get("title") or "")).strip() or bvid
            if bvid not in found:
                found[bvid] = BiliItem(
                    bvid=bvid,
                    title=title[:40],
                    url=f"https://www.bilibili.com/video/{bvid}",
                    saved_at=add_at,
                    source="稍后再看",
                )
    except Exception as e:
        return BiliSyncResult(items=[], error=str(e))

    items = sorted(found.values(), key=lambda x: x.saved_at)
    return BiliSyncResult(items=items)


# —— 3. 真实官方 / AI 字幕抓取 ——
def extract_bvid(url: str) -> str | None:
    m = _BVID_RE.search(url or "")
    if m:
        return m.group(1)
    if url and "b23.tv" in url.lower():
        try:
            r = _session().get(url, allow_redirects=True, timeout=8, stream=True)
            final_url = r.url
            r.close()
            m = _BVID_RE.search(final_url)
            return m.group(1) if m else None
        except Exception:
            return None
    return None


def _get_wbi_mixin_key(s: requests.Session) -> str:
    global _wbi_cache
    key, exp = _wbi_cache
    if key and time.time() < exp:
        return key
    r = s.get("https://api.bilibili.com/x/web-interface/nav", timeout=8).json()
    wbi = (r.get("data") or {}).get("wbi_img") or {}
    img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    raw = img + sub
    if len(raw) < 64:
        return ""
    mixin = "".join(raw[i] for i in _MIXIN_TAB)[:32]
    _wbi_cache = (mixin, time.time() + 6 * 3600)
    return mixin


def _sign_wbi(params: dict, mixin_key: str) -> dict:
    p = dict(params)
    p["wts"] = int(time.time())
    p = dict(sorted(p.items()))
    # 过滤 B 站 WBI 规定字符
    clean = {k: re.sub(r"[!'()*]", "", str(v)) for k, v in p.items()}
    query = urllib.parse.urlencode(clean)
    clean["w_rid"] = hashlib.md5((query + mixin_key).encode()).hexdigest()
    return clean


def fetch_subtitle(url_or_bvid: str, cookies: dict | None) -> str | None:
    """抓取 B 站公开视频的官方/AI 字幕文本（供 DeepSeek 压缩成 30 秒精华版）。"""
    bvid = extract_bvid(url_or_bvid)
    if not bvid:
        return None
    s = _session(cookies)
    try:
        view = s.get("https://api.bilibili.com/x/web-interface/view", params={"bvid": bvid}, timeout=10).json()
        cid = (view.get("data") or {}).get("cid")
        if not cid:
            return None
        mixin = _get_wbi_mixin_key(s)
        params = _sign_wbi({"bvid": bvid, "cid": cid}, mixin) if mixin else {"bvid": bvid, "cid": cid}
        player = s.get("https://api.bilibili.com/x/player/wbi/v2", params=params, timeout=10).json()
        subs = ((player.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
        if not subs:
            return None
        # 优先选中文 / AI 中文字幕
        chosen = next(
            (x for x in subs if "zh" in str(x.get("lan", "")).lower()),
            subs[0],
        )
        sub_url = str(chosen.get("subtitle_url") or "")
        if not sub_url:
            return None
        if sub_url.startswith("//"):
            sub_url = "https:" + sub_url
        body = s.get(sub_url, timeout=10).json().get("body") or []
        lines = [str(x.get("content") or "").strip() for x in body if x.get("content")]
        text = "\n".join(lines).strip()
        return text or None
    except Exception as e:
        log.warning("fetch_subtitle failed for %s: %s", bvid, e)
        return None
