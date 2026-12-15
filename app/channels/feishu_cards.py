"""飞书交互卡片（统一 JSON 2.0）：简洁、极轻、原地刷新。"""
import math
import time
from datetime import datetime

from .. import config
from .. import messages as M
from ..store import Item


def _btn(
    text: str,
    value: dict | None = None,
    *,
    url: str | None = None,
    type_: str = "default",
    size: str = "small",
) -> dict:
    behaviors = (
        [{"type": "open_url", "default_url": url}]
        if url
        else [{"type": "callback", "value": value or {}}]
    )
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": text},
        "type": type_,
        "size": size,
        "behaviors": behaviors,
    }


def _md(content: str) -> dict:
    return {"tag": "markdown", "content": content}


def _header(title: str, template: str = "blue") -> dict:
    return {"title": {"tag": "plain_text", "content": title}, "template": template}


def _wrap(elements: list[dict], header: dict | None = None) -> dict:
    card: dict = {
        "schema": "2.0",
        "config": {"update_multi": True},
        "body": {"elements": elements},
    }
    if header:
        card["header"] = header
    return card


def _btn_rows(buttons: list[dict], per_row: int = 3) -> list[dict]:
    """把按钮按每行 per_row 个排成紧凑的 column_set，手机端不乱换行。"""
    rows = []
    for i in range(0, len(buttons), per_row):
        chunk = buttons[i : i + per_row]
        rows.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "horizontal_spacing": "small",
                "columns": [{"tag": "column", "width": "auto", "elements": [b]} for b in chunk],
            }
        )
    return rows


def _escape_md(text: str) -> str:
    return (text or "").replace("[", "【").replace("]", "】")


# —— 1. 追问卡片 & 结局卡片 ——
def prompt_card(text: str, item: Item | None = None, unlocked: bool = False) -> dict:
    if not item:
        return _wrap([_md(text)])
    cat = f" · 🏷 {item.category}" if item.category else ""
    buttons = [
        _btn("🔗 打开看看", url=item.url, size="medium"),
        _btn("✅ 看完了", {"action": "done", "item_id": item.id}, type_="primary", size="medium"),
        _btn("🗑 不要了", {"action": "drop", "item_id": item.id}, type_="danger", size="medium"),
    ]
    if unlocked:
        buttons.append(_btn("📌 留下", {"action": "keep", "item_id": item.id}, size="medium"))
    # 2x2 等宽排版，手机端不会挤成省略号
    rows = []
    for i in range(0, len(buttons), 2):
        chunk = buttons[i : i + 2]
        rows.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "horizontal_spacing": "small",
                "columns": [
                    {"tag": "column", "width": "weighted", "weight": 1, "elements": [b]}
                    for b in chunk
                ],
            }
        )
    elements = [_md(text), *rows]
    return _wrap(elements, _header(f"⏳ 到期追问{cat}", "orange"))


# —— 2. 收下时的快捷分类卡片 ——
def saved_card(item: Item, categories: list[str], header_title: str = "📥 已收下") -> dict:
    title = _escape_md(item.title)
    cat_line = f"已归类：**{item.category}**" if item.category else "点个标签归类（不点也行）："
    buttons = [
        _btn(
            c,
            {"action": "saved_cat", "item_id": item.id, "cat": c},
            type_="primary" if item.category == c else "default",
        )
        for c in categories
    ]
    elements = [
        _md(f"**[{item.platform}] [{title}]({item.url})**\n{M.EXPIRE_TXT()}后我来找你。\n\n{cat_line}"),
        *_btn_rows(buttons, per_row=5),
    ]
    return _wrap(elements, _header(header_title, "turquoise"))


# —— 3. 我的收藏（左右分栏：左大块标题，右小按钮原地展开操作） ——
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
        elements.append(_md(empty))
        if category:
            elements.extend(
                _btn_rows(
                    [
                        _btn("← 全部收藏", {"action": "nav", "view": "list"}),
                        _btn("🗂 切换分类", {"action": "nav", "view": "categories"}),
                    ],
                    per_row=2,
                )
            )
        return _wrap(elements, _header(title, "indigo"))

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
                            _md(
                                f"**[{it.platform}] [{_escape_md(it.title)}]({it.url})**\n"
                                f"<font color='grey'>{tag}{cat_part}{renew_part}</font>"
                            )
                        ],
                    },
                    {
                        "tag": "column",
                        "width": "auto",
                        "vertical_align": "center",
                        "elements": [
                            _btn(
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
            elements.extend(
                _btn_rows(
                    [
                        _btn(
                            "✅ 看完了",
                            {"action": "list_done", "item_id": it.id, "page": page, "cat": category},
                            type_="primary",
                        ),
                        _btn(
                            "🏷 换分类",
                            {"action": "pick_cat", "item_id": it.id, "page": page, "cat": category},
                        ),
                        _btn(
                            "🗑 不要了",
                            {"action": "list_drop", "item_id": it.id, "page": page, "cat": category},
                            type_="danger",
                        ),
                    ],
                    per_row=3,
                )
            )

    footer_btns: list[dict] = []
    if page > 0:
        footer_btns.append(_btn("⬅️ 上一页", {"action": "list_page", "page": page - 1, "cat": category}))
    if page < total_pages - 1:
        footer_btns.append(_btn("➡️ 下一页", {"action": "list_page", "page": page + 1, "cat": category}))
    if category:
        footer_btns.append(_btn("← 全部收藏", {"action": "nav", "view": "list"}))
        footer_btns.append(_btn("🗂 切换分类", {"action": "nav", "view": "categories"}))
    else:
        footer_btns.append(_btn("🗂 按分类看", {"action": "nav", "view": "categories"}))

    elements.append({"tag": "hr"})
    if total_pages > 1:
        elements.append(_md(f"<font color='grey'>第 {page + 1} / {total_pages} 页</font>"))
    elements.extend(_btn_rows(footer_btns, per_row=4))
    return _wrap(elements, _header(title, "indigo"))


# —— 4. 给单条收藏选分类 ——
def pick_category_card(item: Item, categories: list[str], back_page: int, back_cat: str) -> dict:
    cur = item.category or "未分类"
    cat_buttons = [
        _btn(
            c,
            {
                "action": "set_cat",
                "item_id": item.id,
                "new_cat": c,
                "page": back_page,
                "cat": back_cat,
            },
            type_="primary" if item.category == c else "default",
        )
        for c in categories
    ]
    if item.category:
        cat_buttons.append(
            _btn(
                "取消分类",
                {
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
        *_btn_rows(cat_buttons, per_row=3),
        {"tag": "hr"},
        *_btn_rows([_btn("← 返回列表", {"action": "list_page", "page": back_page, "cat": back_cat})], per_row=1),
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
                {"action": "list_page", "page": 0, "cat": name},
                type_="primary" if count > 0 and name != "__none__" else "default",
            )
        )
    elements: list[dict] = [
        _md("点一个分类，查看里面还在倒计时的收藏："),
        *_btn_rows(buttons, per_row=3),
        {"tag": "hr"},
        *_btn_rows([_btn("← 返回全部收藏", {"action": "nav", "view": "list"})], per_row=1),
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
        elements.append(
            _md(
                f"**[{it.platform}] [{_escape_md(it.title)}]({it.url})**\n"
                f"<font color='grey'>{cat_part}归档于 {dt}{drag_part}</font>"
            )
        )

    if total_pages > 1:
        pager = []
        if page > 0:
            pager.append(_btn("⬅️ 上一页", {"action": "arch_page", "page": page - 1}))
        if page < total_pages - 1:
            pager.append(_btn("➡️ 下一页", {"action": "arch_page", "page": page + 1}))
        elements.append({"tag": "hr"})
        elements.append(_md(f"<font color='grey'>第 {page + 1} / {total_pages} 页</font>"))
        elements.extend(_btn_rows(pager, per_row=2))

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
            f"<font color='grey'>{comment}</font>"
        )
    return _wrap([_md(body)], _header("📊 收藏战绩", "purple"))


# —— 8. 平台账号授权状态 ——
def accounts_card(dy_ok: bool, bili_ok: bool, xhs_ok: bool) -> dict:
    rows = [
        (
            "🎵 抖音",
            "已授权 · 每分钟自动同步" if dy_ok else "未授权",
            "重新扫码" if dy_ok else "扫码登录",
            "auth_douyin",
        ),
        (
            "📺 B 站",
            "已授权 · 每分钟自动同步 + AI 字幕" if bili_ok else "未授权",
            "重新扫码" if bili_ok else "扫码登录",
            "auth_bili",
        ),
        (
            "📕 小红书",
            "已授权 · 按需手动同步（零轮询）" if xhs_ok else "未授权",
            "重新扫码" if xhs_ok else "扫码登录",
            "auth_xhs",
        ),
    ]
    elements: list[dict] = []
    for idx, (name, status, btn_label, action) in enumerate(rows):
        if idx > 0:
            elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "column_set",
                "flex_mode": "none",
                "horizontal_spacing": "small",
                "columns": [
                    {
                        "tag": "column",
                        "width": "weighted",
                        "weight": 5,
                        "vertical_align": "center",
                        "elements": [_md(f"**{name}**\n<font color='grey'>{status}</font>")],
                    },
                    {
                        "tag": "column",
                        "width": "auto",
                        "vertical_align": "center",
                        "elements": [_btn(btn_label, {"action": action})],
                    },
                ],
            }
        )
    elements.append({"tag": "hr"})
    elements.append(
        _md("<font color='grey'>小红书如遇扫码风控，也可直接发 /xhs_cookie 粘贴浏览器 Cookie。</font>")
    )
    return _wrap(elements, _header("⚙️ 平台账号授权", "wathet"))
