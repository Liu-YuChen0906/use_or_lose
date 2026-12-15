"""LLM 压缩器：标准 OpenAI 兼容接口（默认 DeepSeek），不引入重型 SDK。"""
import logging

import requests

from . import config

log = logging.getLogger("llm")
_HTTP = requests.Session()

SYSTEM_PROMPT = (
    "你是一个帮用户克服收藏拖延症的朋友。下面是一条用户收藏了很久但一直没看的视频逐字稿。\n"
    "请把它压缩成 30 秒就能读完的精华版，严格按以下 Markdown 格式输出（段落之间空一行）：\n\n"
    "**核心结论**：一句话说清（不超过 35 字）\n\n"
    "- 要点 1（不超过 35 字）\n"
    "- 要点 2（不超过 35 字）\n"
    "- 要点 3（不超过 35 字）\n\n"
    "👉 **现在就能做**：一条可直接执行的动作（没有就不写）\n\n"
    "要求：说人话、直接给干货、不要寒暄、不要用数字序号 1. 2. 3.、不要用 # 标题。"
)


def is_configured() -> bool:
    return bool(config.LLM_API_KEY)


def compress_to_digest(title: str, transcript: str) -> str | None:
    """把视频逐字稿压成 30 秒精华版。未配置 Key 或失败时返回 None（无缝降级）。"""
    if not (config.LLM_API_KEY and transcript):
        return None
    # 截断过长文本，省 token 且防超时
    trimmed = transcript.strip()[:6000]
    try:
        resp = _HTTP.post(
            f"{config.LLM_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {config.LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": config.LLM_MODEL,
                "temperature": 0.3,
                "max_tokens": 400,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"视频标题：{title}\n\n逐字稿：\n{trimmed}"},
                ],
            },
            timeout=config.LLM_TIMEOUT,
        )
        resp.raise_for_status()
        body = resp.json()
        content = body["choices"][0]["message"]["content"].strip()
        return content or None
    except Exception as e:
        log.warning("LLM compress failed: %s", e)
        return None
