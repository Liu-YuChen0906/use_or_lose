"""所有对用户说的话都在这里。这是产品的"人格"，改文案不用碰逻辑。

人设：一个嘴有点毒、但真心希望你别再自欺欺人的朋友。
原则：不说教、不用感叹号轰炸、给台阶下。
"""
import time

from . import config
from .store import Item


def human_duration(seconds: float) -> str:
    s = max(0, int(seconds))
    if s >= 86400:
        return f"{round(s / 86400)} 天"
    if s >= 3600:
        return f"{round(s / 3600)} 小时"
    if s >= 60:
        return f"{round(s / 60)} 分钟"
    return f"{s} 秒"


EXPIRE_TXT = lambda: human_duration(config.EXPIRE_SECONDS)  # noqa: E731
GRACE_TXT = lambda: human_duration(config.GRACE_SECONDS)  # noqa: E731

HELP = (
    "我是一个会过期的收藏夹。\n\n"
    "把抖音 / 小红书 / 任何链接分享给我，我先替你收着。\n"
    "{expire}后我会回来找你：看完了就归档，不想要就扔掉，想留下也行——"
    "但每多拖一次，留下就难一点。\n"
    "我来找你之后 {grace} 内不理我，它就自动过期。\n\n"
    "/list  还在倒计时的收藏\n"
    "/stats  你的收藏战绩"
)


def help_text() -> str:
    return HELP.format(expire=EXPIRE_TXT(), grace=GRACE_TXT())


def saved(item: Item) -> str:
    return f"收下了：「{item.title}」\n{EXPIRE_TXT()}后我来找你。"


def duplicate(item: Item) -> str:
    left = human_duration(item.due_at - time.time())
    if item.status == "asking":
        return f"「{item.title}」你已经存过了，而且它正在等你做决定。往上翻翻？"
    return f"「{item.title}」你已经存过了，还有 {left} 到期。"


def no_link() -> str:
    return "没看到链接。把抖音 / 小红书的「分享 → 复制链接」内容直接发我就行。"


def prompt(item: Item) -> str:
    """到期追问。语气随续命次数逐级升级。"""
    t, n, g = item.title, item.keep_count, GRACE_TXT()
    if n == 0:
        return (
            f"⏳ {EXPIRE_TXT()}前你存了这条：\n「{t}」\n\n"
            f"现在它到期了。点开看一眼，再决定它的命运。\n"
            f"{g}内不理我，它就没了。"
        )
    if n == 1:
        return (
            f"又是它：「{t}」\n\n"
            f"你已经放过它一次了。这次「留下」按钮 {item.unlock_seconds} 秒后才出现——先去看看吧。"
        )
    if n == 2:
        if item.summary:
            return (
                f"第三次了：「{t}」\n\n"
                f"拖这么久还没看，我帮你压成了 30 秒精华版，现在看完就归档吧：\n\n"
                f"{item.summary}\n\n"
                "如果还想留下，得用一句话告诉我：为什么还需要它？"
            )
        return (
            f"第三次了：「{t}」\n\n"
            "这次想留下，得用一句话告诉我：你为什么还需要它？"
        )
    reason = f"\n上次你说：「{item.last_reason}」" if item.last_reason else ""
    if item.summary:
        return (
            f"「{t}」已经被你续命 {n} 次了。{reason}\n\n"
            f"30 秒精华版再递给你一次：\n\n{item.summary}\n\n"
            "看完就归档，或者放过它吧。"
        )
    return (
        f"「{t}」已经被你续命 {n} 次了。{reason}\n\n"
        "说真的，要么现在花几分钟看完，要么放过它，也放过你自己。"
    )


def unlocked_hint() -> str:
    return "（「留下」解锁了）"


def archived(item: Item) -> str:
    if item.keep_count == 0:
        return f"✅ 「{item.title}」看完归档。干脆。"
    return f"✅ 「{item.title}」拖了 {item.keep_count} 次，终于看完了。这次是真的收下了。"


def dropped(item: Item) -> str:
    return f"🗑 「{item.title}」扔掉了。承认不需要，也是一种整理。"


def kept(item: Item) -> str:
    return f"📌 「{item.title}」再给它 {EXPIRE_TXT()}。这是第 {item.keep_count} 次续命。"


def ask_reason(item: Item) -> str:
    return f"一句话就行：为什么还要留着「{item.title}」？"


def expired(item: Item) -> str:
    return (
        f"💨 「{item.title}」过期了，已销毁。\n"
        "没关系，真正重要的东西，你会再遇到的。"
    )


def not_actionable() -> str:
    return "这条已经处理过啦。"


def list_text(items: list[Item]) -> str:
    if not items:
        return "收藏夹是空的。清爽。"
    now = time.time()
    lines = []
    for it in items:
        if it.status == "asking":
            tag = "⚠️ 等你决定"
        else:
            tag = f"{human_duration(it.due_at - now)}后到期"
        renew = f" · 续命{it.keep_count}次" if it.keep_count else ""
        lines.append(f"· [{it.platform}] {it.title}\n   {tag}{renew}")
    return f"还在倒计时的 {len(items)} 条：\n\n" + "\n".join(lines)


def stats_text(s: dict) -> str:
    total = s.get("total", 0)
    if not total:
        return "还没收过东西。分享一条链接给我试试？"
    done = s.get("archived", 0)
    rate = round(done / total * 100)
    return (
        f"一共收过 {total} 条\n"
        f"✅ 看完 {done}　🗑 扔掉 {s.get('dropped', 0)}　💨 过期 {s.get('expired', 0)}\n"
        f"⏳ 还在倒计时 {s.get('active', 0) + s.get('asking', 0)}\n\n"
        f"真正看完率：{rate}%"
    )
