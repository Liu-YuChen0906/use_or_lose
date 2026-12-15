"""从抖音 / 小红书 / 任意分享文案里抠出链接和一个像样的标题。"""
import re
from dataclasses import dataclass

URL_RE = re.compile(r"https?://[^\s，,。<>\"'）)】]+")

_NOISE = [
    r"\d+(\.\d+)?\s*复制打开抖音，?看看",
    r"复制此链接，打开抖音搜索，直接观看视频！?",
    r"复制打开抖音，?看看",
    r"发布了一篇小红书笔记，快来看吧！?",
    r"复制本条信息，打开【小红书】App查看精彩内容！?",
    r"[a-zA-Z0-9]{2,}:/\s*[\w@.]*",  # 抖音尾巴里的口令码
    r"\d{2}/\d{2}",
    r"😆\s*\w+\s*😆",
]


@dataclass
class ParsedLink:
    url: str
    platform: str
    title: str


def detect_platform(url: str) -> str:
    u = url.lower()
    if "douyin.com" in u or "iesdouyin.com" in u:
        return "抖音"
    if "xhslink.com" in u or "xiaohongshu.com" in u:
        return "小红书"
    if "bilibili.com" in u or "b23.tv" in u:
        return "B站"
    if "weixin.qq.com" in u:
        return "公众号"
    return "链接"


def parse(text: str) -> ParsedLink | None:
    m = URL_RE.search(text or "")
    if not m:
        return None
    url = m.group(0).rstrip(".")
    platform = detect_platform(url)

    rest = URL_RE.sub(" ", text)
    for pat in _NOISE:
        rest = re.sub(pat, " ", rest)
    # 抖音：「【某某的作品】标题」→ 只要标题
    rest = re.sub(r"【[^】]*的作品】", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip(" ，,。#")
    title = rest[:40] + ("…" if len(rest) > 40 else "")
    if not title:
        title = f"一条{platform}" if platform != "链接" else url[:40]
    return ParsedLink(url=url, platform=platform, title=title)
