"""飞书交互卡片：把机器人做成"装在聊天里的轻量软件"。

所有页面（我的收藏 / 分类 / 已归档 / 战绩）都带底部导航栏，
点按钮在原卡片上就地刷新，不刷屏。
"""
import math
import time
from datetime import datetime

from .. import config
from .. import messages as M
from ..store import Item


def _btn(text: str, type_: str = "default", **extra) -> dict:
    return {"tag": "button", "text": {"tag": "plain_text", "content": text}, "type": type_, **extra}


def _md(content: str) -> dict:
    return {"tag": "div", "text": {"tag": "lark_md", "content": content}}


def _note(content: str) -> dict:
    return {"tag": "note", "elements": [{"tag": "lark_md", "content": content}]}


def _header(title: str, template: str = "blue") -> dict:
    return {"title": {"tag": "plain_text", "content": title}, "template": template}


def _wrap(elements: list[dict], header: dict | None = None) -> dict:
    card: dict = {"config": {"wide_screen_mode": True, "update_multi": True}, "elements": elements}
    if header:
        card["header"] = header
    return card


def _escape_md(text: str) -> str:
    return (text or "").replace("[", "【").replace("]", "】")


# —— 1. 追问卡片 & 结局卡片 ——
def prompt_card(text: str, item: Item | None = None, unlocked: bool = False) -> dict:
    if not item:
        return _wrap([{"tag": "div", "text": {"tag": "plain_text", "content": text}}])
    cat = f" · 🏷 {item.category}" if item.category else ""
    elements: list[dict] = [
        {"tag": "div", "text": {"tag": "plain_text", "content": text}},
        {
            "tag": "action",
            "actions": [
                _btn("🔗 打开看看", "default", url=item.url),
                _btn("✅ 看完了", "primary", value={"action": "done", "item_id": item.id}),
                _btn("🗑 不要了", "danger", value={"action": "drop", "item_id": item.id}),
                *(
                    [_btn("📌 留下", "default", value={"action": "keep", "item_id": item.id})]
                    if unlocked
                    else []
                ),
            ],
        },
    ]
    return _wrap(elements, _header(f"⏳ 到期追问{cat}", "orange"))


# —— 2. 收下时的快捷分类卡片 ——
def saved_card(item: Item, categories: list[str], header_title: str = "📥 已收下") -> dict:
    title = _escape_md(item.title)
    cat_line = f"已归类：**{item.category}**" if item.category else "点个标签归类（不点也行）："
    elements: list[dict] = [
        _md(f"**[{item.platform}] [{title}]({item.url})**\n{M.EXPIRE_TXT()}后我来找你。\n\n{cat_line}"),
        {
            "tag": "action",
            "actions": [
                _btn(
                    c,
                    "primary" if item.category == c else "default",
                    value={"action": "saved_cat", "item_id": item.id, "cat": c},
                )
                for c in categories
            ],
        },
    ]
    return _wrap(elements, _header(header_title, "turquoise"))


def _btn2(text: str, value: dict, type_: str = "default", size: str = "small") -> dict:
    """飞书卡片 JSON 2.0 按钮（可直接放进 column_set 分栏里）。"""
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": type_,
        "size": size,
        "behaviors": [{"type": "callback", "value": value}],
    }


def _wrap2(elements: list[dict], header: dict | None = None) -> dict:
    card: dict = {
        "schema": "2.0",
        "config": {"update_multi": True},
        "body": {"elements": elements},
    }
    if header:
        card["header"] = header
    return card


# —— 3. 我的收藏（JSON 2.0 左右分栏：左大块标题，右小按钮原地展开操作） ——
def list_card(items: list[Item], page: int = 0, category: str = "", expanded_id: int = 0) -> dict:
    total = len(items)
    if not category:
        title = f"📚 我的收藏（{total}）"
    elif category == "__none__":
        title = f"📚 收藏 · 未分类（{total}）"
    else:
        title = f"📚 收藏 · {category}（{total}）"

    elements: list[dict] = []
    if not items:
        empty = "这里空空的。清爽。" if not category else "这个分类下还没有倒计时的收藏。"
        elements.append({"tag": "markdown", "content": empty})
        if category:
            elements.append(
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "horizontal_spacing": "small",
                    "columns": [
                        {
                            "tag": "column",
                            "width": "auto",
                            "elements": [_btn2("← 全部收藏", {"action": "nav", "view": "list"})],
                        },
                        {
                            "tag": "column",
                            "width": "auto",
                            "elements": [_btn2("🗂 切换分类", {"action": "nav", "view": "categories"})],
                        },
                    ],
                }
            )
        return _wrap2(elements, _header(title, "indigo"))

    page_size = config.PAGE_SIZE
    total_pages = max(1, math.ceil(total / page_size))
    page = max(0, min(page, total_pages - 1))
    chunk = items[page * page_size : (page + 1) * page_size]
    now = time.time()

    for idx, it in enumerate(chunk):
        if idx > 0:
            elements.append({"tag": "hr"})
        tag = "⚠️ 等你决定" if it.status == "asking" else f"⏳ {M.human_duration(it.due_at - now)}后到期"
        cat_part = f" · 🏷 {it.category}" if it.category else ""
        renew_part = f" · 续命{it.keep_count}次" if it.keep_count else ""
        is_open = it.id == expanded_id
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "background_style": "default",
                "horizontal_spacing": "small",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 5,
                        "vertical_align": "center",
                        "elements": [
                            {
                                "tag": "markdown",
                                "content": (
                                    f"**[{it.platform}] [{_escape_md(it.title)}]({it.url})**\n"
                                    f"<font color='grey'>{tag}{cat_part}{renew_part}</font>"
                                ),
                            }
                        ],
                    },
                    {
                        "tag": "column",
                        "width": "auto",
                        "vertical_align": "center",
                        "elements": [
                            _btn2(
                                "▴" if is_open else "▾",
                                {
                                    "action": "list_expand",
                                    "item_id": 0 if is_open else it.id,
                                    "page": page,
                                    "cat": category,
                                },
                            )
                        ],
                    },
                ],
            }
        )
        if is_open:
            elements.append(
                {
                    "tag": "column_set",
                    "flex_mode": "none",
                    "horizontal_spacing": "small",
                    "columns": [
                        {
                            "tag": "column",
                            "width": "auto",
                            "elements": [
                                _btn2(
                                    "✅ 看完了",
                                    {"action": "list_done", "item_id": it.id, "page": page, "cat": category},
                                    type_="primary",
                                )
                            ],
                        },
                        {
                            "tag": "column",
                            "width": "auto",
                            "elements": [
                                _btn2(
                                    "🏷 换分类",
                                    {"action": "pick_cat", "item_id": it.id, "page": page, "cat": category},
                                )
                            ],
                        },
                        {
                            "tag": "column",
                            "width": "auto",
                            "elements": [
                                _btn2(
                                    "🗑 不要了",
                                    {"action": "list_drop", "item_id": it.id, "page": page, "cat": category},
                                    type_="danger",
                                )
                            ],
                        },
                    ],
                }
            )

    footer_cols: list[dict] = []
    if page > 0:
        footer_cols.append(
            {
                "tag": "column",
                "width": "auto",
                "elements": [
                    _btn2("⬅️ 上一页", {"action": "list_page", "page": page - 1, "cat": category})
                ],
            }
        )
    if page < total_pages - 1:
        footer_cols.append(
            {
                "tag": "column",
                "width": "auto",
                "elements": [
                    _btn2("➡️ 下一页", {"action": "list_page", "page": page + 1, "cat": category})
                ],
            }
        )
    if category:
        footer_cols.append(
            {
                "tag": "column",
                "width": "auto",
                "elements": [_btn2("← 全部收藏", {"action": "nav", "view": "list"})],
            }
        )
        footer_cols.append(
            {
                "tag": "column",
                "width": "auto",
                "elements": [_btn2("🗂 切换分类", {"action": "nav", "view": "categories"})],
            }
        )
    else:
        footer_cols.append(
            {
                "tag": "column",
                "width": "auto",
                "elements": [_btn2("🗂 按分类看", {"action": "nav", "view": "categories"})],
            }
        )

    elements.append({"tag": "hr"})
    if total_pages > 1:
        elements.append({"tag": "markdown", "content": f"<font color='grey'>第 {page + 1} / {total_pages} 页</font>"})
    elements.append(
        {
            "tag": "column_set",
            "flex_mode": "none",
            "horizontal_spacing": "small",
            "columns": footer_cols,
        }
    )

    return _wrap2(elements, _header(title, "indigo"))


# —— 4. 给单条收藏选分类 ——
def pick_category_card(item: Item, categories: list[str], back_page: int, back_cat: str) -> dict:
    cur = item.category or "未分类"
    cat_buttons = [
        _btn(
            c,
            "primary" if item.category == c else "default",
            value={
                "action": "set_cat",
                "item_id": item.id,
                "new_cat": c,
                "page": back_page,
                "cat": back_cat,
            },
        )
        for c in categories
    ]
    if item.category:
        cat_buttons.append(
            _btn(
                "取消分类",
                "default",
                value={
                    "action": "set_cat",
                    "item_id": item.id,
                    "new_cat": "",
                    "page": back_page,
                    "cat": back_cat,
                },
            )
        )
    elements: list[dict] = [
        _md(f"给 **「{_escape_md(item.title)}」** 选个分类：\n当前：**{cur}**"),
        {"tag": "action", "actions": cat_buttons},
        {
            "tag": "action",
            "actions": [
                _btn(
                    "← 返回列表",
                    "default",
                    value={"action": "list_page", "page": back_page, "cat": back_cat},
                )
            ],
        },
    ]
    return _wrap(elements, _header("🏷 选择分类", "turquoise"))


# —— 5. 分类总览 ——
def categories_card(cat_counts: list[tuple[str, int]]) -> dict:
    buttons = []
    for name, count in cat_counts:
        label = f"未分类 ({count})" if name == "__none__" else f"{name} ({count})"
        buttons.append(
            _btn(
                label,
                "primary" if count > 0 and name != "__none__" else "default",
                value={"action": "list_page", "page": 0, "cat": name},
            )
        )
    elements: list[dict] = [
        _md("点一个分类，查看里面还在倒计时的收藏："),
        {"tag": "action", "actions": buttons},
        {
            "tag": "action",
            "actions": [_btn("← 返回全部收藏", "default", value={"action": "nav", "view": "list"})],
        },
    ]
    return _wrap(elements, _header("🗂 分类", "wathet"))


# —— 6. 已归档 ——
def archived_card(items: list[Item], page: int = 0) -> dict:
    total = len(items)
    title = f"✅ 已归档（{total}）"
    elements: list[dict] = []
    if not items:
        elements.append(_md("还没有归档的收藏。真正看完一条，它就会出现在这里。"))
        return _wrap(elements, _header(title, "green"))

    page_size = config.PAGE_SIZE
    total_pages = max(1, math.ceil(total / page_size))
    page = max(0, min(page, total_pages - 1))
    chunk = items[page * page_size : (page + 1) * page_size]

    for idx, it in enumerate(chunk):
        if idx > 0:
            elements.append({"tag": "hr"})
        dt = datetime.fromtimestamp(it.closed_at or it.created_at).strftime("%m-%d %H:%M")
        cat_part = f"🏷 {it.category} · " if it.category else ""
        drag_part = f" · 拖了{it.keep_count}次终于看完" if it.keep_count else ""
        elements.append(_md(f"**[{it.platform}] [{_escape_md(it.title)}]({it.url})**"))
        elements.append(_note(f"{cat_part}归档于 {dt}{drag_part}"))

    if total_pages > 1:
        pager = []
        if page > 0:
            pager.append(_btn("⬅️ 上一页", "default", value={"action": "arch_page", "page": page - 1}))
        if page < total_pages - 1:
            pager.append(_btn("➡️ 下一页", "default", value={"action": "arch_page", "page": page + 1}))
        elements.append(_note(f"第 {page + 1} / {total_pages} 页"))
        elements.append({"tag": "action", "actions": pager})

    return _wrap(elements, _header(title, "green"))


# —— 7. 战绩 ——
def stats_card(s: dict) -> dict:
    total = s.get("total", 0)
    if not total:
        body = "还没收过东西。分享一条链接给我试试？"
    else:
        done = s.get("archived", 0)
        dropped = s.get("dropped", 0)
        expired = s.get("expired", 0)
        open_n = s.get("active", 0) + s.get("asking", 0)
        rate = round(done / total * 100)
        if rate >= 60:
            comment = "执行力可以，收藏夹没变成墓地。"
        elif rate >= 30:
            comment = "还在可控范围，继续保持。"
        else:
            comment = "囤得有点多，下次点收藏前先想想真看不看。"
        body = (
            f"真正看完率：**{rate}%**\n"
            f"一共收过 **{total}** 条\n\n"
            f"✅ 看完 **{done}**　🗑 扔掉 **{dropped}**　💨 过期 **{expired}**　⏳ 倒计时 **{open_n}**\n"
            f"近 7 天：收下 {s.get('week_saved', 0)} 条，看完 {s.get('week_archived', 0)} 条\n\n"
            f"_{comment}_"
        )
    elements = [_md(body)]
    return _wrap(elements, _header("📊 收藏战绩", "purple"))
