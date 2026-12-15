"""渠道无关的交互逻辑：按钮点了什么、用户发来一段文字该怎么办。"""
from dataclasses import dataclass

from . import messages as M
from .store import Item, Store


@dataclass
class Outcome:
    text: str
    final: bool  # True = 这条收藏已结束，追问卡片应该收起按钮
    ask_reason: bool = False
    item: Item | None = None


def decide(
    store: Store, item_id: int, chat_id: str, action: str, *, allow_active: bool = False
) -> Outcome:
    item = store.get(item_id)
    valid = ("active", "asking") if (allow_active and action in ("done", "drop")) else ("asking",)
    if not item or item.chat_id != chat_id or item.status not in valid:
        return Outcome(M.not_actionable(), final=True)
    if action == "done":
        item = store.archive(item_id)
        return Outcome(M.archived(item), final=True, item=item)
    if action == "drop":
        item = store.drop(item_id)
        return Outcome(M.dropped(item), final=True, item=item)
    if action == "keep":
        if item.needs_reason:
            store.await_reason(item)
            return Outcome(M.ask_reason(item), final=False, ask_reason=True, item=item)
        item = store.keep(item_id)
        return Outcome(M.kept(item), final=True, item=item)
    return Outcome(M.not_actionable(), final=True)


@dataclass
class TextReply:
    text: str
    kept_item: Item | None = None   # 通过写理由续命的那条，渠道层可据此收起旧卡片按钮
    saved_item: Item | None = None  # 新收下的那条，渠道层可附带分类按钮
    view: str | None = None         # 触发卡片页面：list / categories / archived / stats
    special: str | None = None      # 特殊动作：douyin_auth


def handle_text(store: Store, channel: str, chat_id: str, text: str) -> TextReply:
    text = (text or "").strip()
    cmd = text.split()[0].lower() if text else ""
    if cmd in ("/start", "/help", "help", "帮助"):
        return TextReply(M.help_text())
    if cmd in ("/list", "list", "列表", "收藏", "我的收藏"):
        return TextReply(M.list_text(store.list_open(channel, chat_id)), view="list")
    if cmd in ("/cat", "/categories", "分类"):
        return TextReply("", view="categories")
    if cmd in ("/archive", "/archived", "归档", "已归档"):
        return TextReply("", view="archived")
    if cmd in ("/stats", "stats", "战绩"):
        return TextReply(M.stats_text(store.stats(channel, chat_id)), view="stats")
    if cmd in ("/douyin", "抖音登录", "抖音授权"):
        return TextReply("", special="douyin_auth")
    if cmd in ("/bili", "/bilibili", "b站登录", "b站授权"):
        return TextReply("", special="bili_auth")
    if cmd in ("/xhs", "小红书登录", "小红书授权"):
        return TextReply("", special="xhs_auth")
    if cmd == "/xhs_cookie":
        return TextReply(text[len("/xhs_cookie") :].strip(), special="xhs_cookie")
    if cmd in ("/sync_xhs", "同步小红书"):
        return TextReply("", special="sync_xhs")
    if cmd in ("/accounts", "账号", "授权状态"):
        return TextReply("", special="accounts")
    if cmd in ("/sync", "同步", "同步抖音", "同步b站"):
        return TextReply("", special="sync_all")

    # 正在等"留下理由"？那这句话就是理由（除非它其实是一条新链接）
    item, dup = store.save(channel, chat_id, text)
    if item:
        if dup:
            return TextReply(M.duplicate(item))
        return TextReply(M.saved(item), saved_item=item)
    pending = store.pop_pending_reason(channel, chat_id)
    if pending:
        kept = store.keep(pending.id, reason=text)
        return TextReply(M.kept(kept), kept_item=kept)
    return TextReply(M.no_link())
