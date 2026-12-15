"""封装抖音官方 douyin-open-cli：提取视频 ID、拉取官方逐字稿、非阻塞扫码登录。"""
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass

import requests

from . import config

log = logging.getLogger("douyin")

_VIDEO_ID_RE = re.compile(r"/(?:video|note)/(\d+)|[?&]modal_id=(\d+)")
_HTTP = requests.Session()
_HTTP.headers.update(
    {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        )
    }
)


def is_available() -> bool:
    return shutil.which(config.DOUYIN_CLI_BIN) is not None


def extract_video_id(url: str) -> str | None:
    """从抖音短链或长链里解析出纯数字 video_id。"""
    m = _VIDEO_ID_RE.search(url or "")
    if m:
        return m.group(1) or m.group(2)
    if not url or ("douyin.com" not in url.lower() and "iesdouyin.com" not in url.lower()):
        return None
    try:
        resp = _HTTP.get(url, allow_redirects=True, timeout=10, stream=True)
        final_url = resp.url
        resp.close()
        m = _VIDEO_ID_RE.search(final_url)
        return (m.group(1) or m.group(2)) if m else None
    except Exception as e:
        log.warning("resolve douyin url failed (%s): %s", url, e)
        return None


def _run_cli(*args: str) -> dict:
    if not is_available():
        return {"ok": False, "error": {"code": "CLI_NOT_FOUND", "message": "douyin-open-cli 未安装"}}
    cmd = [config.DOUYIN_CLI_BIN, *args]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=config.DOUYIN_CLI_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "TIMEOUT", "message": "CLI 执行超时"}}
    raw = (proc.stdout or proc.stderr or "").strip()
    # auth login --begin 会在 JSON 前后输出 ASCII 二维码和提示行，逐行找 JSON 对象
    for line in reversed(raw.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                pass
    try:
        return json.loads(raw) if raw else {"ok": False, "error": {"code": "EMPTY", "message": ""}}
    except json.JSONDecodeError:
        return {"ok": False, "error": {"code": "BAD_JSON", "message": raw[:200]}}


def _deep_find_text(obj) -> str | None:
    """从 CLI 返回的嵌套 JSON 中找到 high_quality_text（兼容字段层级变化）。"""
    if isinstance(obj, dict):
        for k in ("high_quality_text", "text", "transcript"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for v in obj.values():
            found = _deep_find_text(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _deep_find_text(item)
            if found:
                return found
    return None


@dataclass
class TranscriptResult:
    text: str | None = None
    auth_required: bool = False
    error: str | None = None


def fetch_transcript(url: str) -> TranscriptResult:
    """获取抖音视频逐字稿（扩展接口）。

    说明：官方 douyin-open-cli 的 `video text` 目前仅允许查询自己发布的视频，
    他人视频会返回 err_no=28001007。后续如需支持任意公开视频，在此函数内替换为
    「第三方视频音频解析 API + 云端 ASR」即可，上层 LLM 压缩与追问流程无需改动。
    """
    if not is_available():
        return TranscriptResult(error="CLI_NOT_FOUND")
    vid = extract_video_id(url)
    if not vid:
        return TranscriptResult(error="NO_VIDEO_ID")
    res = _run_cli("video", "text", "--video-id", vid)
    if res.get("ok"):
        text = _deep_find_text(res.get("data"))
        if text:
            return TranscriptResult(text=text)
        return TranscriptResult(error="EMPTY_TEXT")
    err = res.get("error") or {}
    code = str(err.get("code") or "")
    if code in ("AUTH_REQUIRED", "TOKEN_MISSING", "CREDENTIALS_MISSING"):
        return TranscriptResult(auth_required=True, error=code)
    return TranscriptResult(error=f"{code}: {err.get('message', '')}".strip(": "))


@dataclass
class LoginBegin:
    ok: bool
    already_logged_in: bool = False
    qr_image_path: str | None = None
    verification_url: str | None = None
    retry_after: int = 3
    error: str | None = None


def auth_begin() -> LoginBegin:
    res = _run_cli("auth", "login", "--begin")
    data = res.get("data") or {}
    status = str(data.get("status") or "").lower()
    if res.get("ok") and (status in ("logged_in", "authorized", "completed") or data.get("logged_in")):
        return LoginBegin(ok=True, already_logged_in=True)
    qr = data.get("qr_image_path")
    vurl = data.get("verification_url")
    if qr or vurl:
        return LoginBegin(
            ok=True,
            qr_image_path=qr,
            verification_url=vurl,
            retry_after=max(2, int(data.get("retry_after_seconds") or 3)),
        )
    err = res.get("error") or {}
    return LoginBegin(ok=False, error=str(err.get("message") or err.get("code") or res))


def auth_complete() -> tuple[str, int]:
    """返回 (status, retry_after_seconds)，status 为 'ok' | 'pending' | 'failed'。"""
    res = _run_cli("auth", "login", "--complete")
    data = res.get("data") or {}
    status = str(data.get("status") or "").lower()
    if res.get("ok") and status != "pending":
        return "ok", 0
    if status == "pending" or str((res.get("error") or {}).get("code") or "") == "AUTH_PENDING":
        return "pending", max(2, int(data.get("retry_after_seconds") or 3))
    return "failed", 0


@dataclass
class FavoriteItem:
    video_id: str
    title: str
    url: str
    collect_time_us: int = 0


@dataclass
class FavoritesResult:
    items: list[FavoriteItem]
    auth_required: bool = False
    error: str | None = None


def _extract_favorite_list(data) -> list[dict]:
    """兼容不同版本的列表字段名，从 data 里找到作品数组。"""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in ("Items", "list", "items", "videos", "aweme_list", "collect_list", "data"):
            v = data.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
            if isinstance(v, dict):
                found = _extract_favorite_list(v)
                if found:
                    return found
    return []


def _parse_favorite(raw: dict) -> FavoriteItem | None:
    info = raw.get("ItemInfo") if isinstance(raw.get("ItemInfo"), dict) else raw
    base = info.get("BaseInfo") if isinstance(info.get("BaseInfo"), dict) else info
    share = info.get("ShareInfo") if isinstance(info.get("ShareInfo"), dict) else {}

    vid = str(
        base.get("Id")
        or base.get("item_id")
        or base.get("video_id")
        or base.get("aweme_id")
        or base.get("ItemId")
        or base.get("VideoId")
        or base.get("id")
        or ""
    ).strip()
    url = str(
        share.get("Url")
        or base.get("share_url")
        or base.get("ShareUrl")
        or base.get("url")
        or base.get("video_url")
        or (f"https://www.douyin.com/video/{vid}" if vid else "")
    ).strip()
    if not url:
        return None
    # 抖音 ShareInfo.Url 每次带不同的追踪 query 参数，去掉 query 保持稳定去重
    if "?" in url and ("douyin.com" in url.lower() or "iesdouyin.com" in url.lower()):
        url = url.split("?", 1)[0]
    title = str(
        base.get("ItemTitle")
        or base.get("Caption")
        or base.get("Desc")
        or base.get("title")
        or base.get("Title")
        or base.get("desc")
        or base.get("caption")
        or ""
    ).strip()
    title = re.sub(r"\s+", " ", title)
    if not title:
        title = f"抖音视频 {vid[-6:]}" if vid else "一条抖音"
    ts = int(
        base.get("collect_time")
        or base.get("CollectTime")
        or 0
    )
    # 兼容秒 / 毫秒 / 微秒，统一折算为微秒
    if 0 < ts < 10**11:
        ts *= 1_000_000
    elif 10**11 <= ts < 10**14:
        ts *= 1_000
    return FavoriteItem(video_id=vid, title=title[:40], url=url, collect_time_us=ts)


def _extract_item_ids(data) -> list[str]:
    """提取 ItemIds（包含被抖音从 Items 详情里筛掉的作品 ID）。"""
    if isinstance(data, dict):
        ids = data.get("ItemIds")
        if isinstance(ids, list):
            return [str(x).strip() for x in ids if x]
        if isinstance(data.get("data"), dict):
            return _extract_item_ids(data["data"])
    return []


def _extract_paging(data) -> tuple[bool, int]:
    """提取 HasMore 和 Cursor（微秒），用于分页拉全同一分钟内超过 30 条的收藏。"""
    if isinstance(data, dict):
        if "HasMore" in data or "Cursor" in data:
            return bool(data.get("HasMore")), int(data.get("Cursor") or 0)
        if isinstance(data.get("data"), dict):
            return _extract_paging(data["data"])
    return False, 0


def fetch_favorites(min_time_us: int = 0, count: int = 30, max_pages: int = 5) -> FavoritesResult:
    """调用 douyin-open-cli user favorites 增量拉取抖音收藏作品（支持自动翻页）。"""
    if not is_available():
        return FavoritesResult(items=[], error="CLI_NOT_FOUND")
    per_page = max(1, min(count, 30))
    all_items: list[FavoriteItem] = []
    seen_ids: set[str] = set()
    max_time_us = 0

    for _ in range(max_pages):
        args = ["user", "favorites", "--count", str(per_page)]
        if min_time_us > 0:
            args.extend(["--min-time", str(min_time_us)])
        if max_time_us > 0:
            args.extend(["--max-time", str(max_time_us)])
        res = _run_cli(*args)
        if not res.get("ok"):
            err = res.get("error") or {}
            code = str(err.get("code") or "")
            if code in ("AUTH_REQUIRED", "TOKEN_MISSING", "CREDENTIALS_MISSING"):
                return FavoritesResult(items=all_items, auth_required=True, error=code)
            return FavoritesResult(
                items=all_items, error=f"{code}: {err.get('message', '')}".strip(": ")
            )

        raw_data = res.get("data")
        raw_list = _extract_favorite_list(raw_data)
        for r in raw_list:
            it = _parse_favorite(r)
            if it and (not it.video_id or it.video_id not in seen_ids):
                all_items.append(it)
                if it.video_id:
                    seen_ids.add(it.video_id)
        # 兜底：被抖音从 Items 详情里筛掉的作品，仍用 ItemIds 里的 ID 收进来
        for vid in _extract_item_ids(raw_data):
            if vid not in seen_ids:
                seen_ids.add(vid)
                all_items.append(
                    FavoriteItem(
                        video_id=vid,
                        title=f"版权限制视频{vid[-4:]}",
                        url=f"https://www.douyin.com/video/{vid}",
                    )
                )

        has_more, cursor = _extract_paging(raw_data)
        # 无 min_time_us 时只拉首页（不倒灌全部历史）；有 min_time_us 时翻页拉全时间窗口
        if not (min_time_us > 0 and has_more and cursor > min_time_us and cursor != max_time_us):
            break
        max_time_us = cursor

    return FavoritesResult(items=all_items)
