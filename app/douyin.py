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
    """调用官方 douyin-open-cli 获取公开视频的逐字稿。"""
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
