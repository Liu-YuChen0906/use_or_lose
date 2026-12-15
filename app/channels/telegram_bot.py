"""Telegram 渠道：长轮询，本机直接跑，不需要公网服务器。"""
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .. import config
from .. import messages as M
from ..service import decide, handle_text
from ..store import Item, Store

CH = "telegram"
log = logging.getLogger(CH)
store = Store()


def keyboard(item: Item, unlocked: bool) -> InlineKeyboardMarkup:
    row2 = [
        InlineKeyboardButton("✅ 看完了", callback_data=f"done:{item.id}"),
        InlineKeyboardButton("🗑 不要了", callback_data=f"drop:{item.id}"),
    ]
    if unlocked:
        row2.append(InlineKeyboardButton("📌 留下", callback_data=f"keep:{item.id}"))
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔗 打开看看", url=item.url)], row2])


# —— 调度 ——
async def tick(ctx: ContextTypes.DEFAULT_TYPE):
    for item in store.due_items(CH):
        try:
            msg = await ctx.bot.send_message(
                chat_id=int(item.chat_id), text=M.prompt(item), reply_markup=keyboard(item, False)
            )
        except TelegramError as e:
            log.warning("send prompt failed for item %s: %s", item.id, e)
            continue
        store.mark_asking(item.id, str(msg.message_id))
        ctx.job_queue.run_once(unlock, when=item.unlock_seconds, data=item.id)

    for item in store.overdue_asks(CH):
        item = store.expire(item.id)
        await _close_prompt(ctx, item, M.expired(item))


async def unlock(ctx: ContextTypes.DEFAULT_TYPE):
    """「留下」按钮延迟出现：先看，再决定。"""
    item = store.get(ctx.job.data)
    if not item or item.status != "asking" or not item.prompt_msg_id:
        return
    try:
        await ctx.bot.edit_message_text(
            chat_id=int(item.chat_id),
            message_id=int(item.prompt_msg_id),
            text=M.prompt(item) + "\n\n" + M.unlocked_hint(),
            reply_markup=keyboard(item, True),
        )
    except TelegramError as e:
        log.warning("unlock failed for item %s: %s", item.id, e)


async def _close_prompt(ctx, item: Item, text: str):
    """把追问卡片替换成结局文案、收起按钮。"""
    if not item.prompt_msg_id:
        await ctx.bot.send_message(chat_id=int(item.chat_id), text=text)
        return
    try:
        await ctx.bot.edit_message_text(
            chat_id=int(item.chat_id), message_id=int(item.prompt_msg_id), text=text
        )
    except TelegramError:
        await ctx.bot.send_message(chat_id=int(item.chat_id), text=text)


# —— 用户交互 ——
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    chat_id = str(update.effective_chat.id)
    r = handle_text(store, CH, chat_id, update.message.text)
    if r.kept_item:
        await _close_prompt(ctx, r.kept_item, r.text)
        await update.message.reply_text("记下了。")
    else:
        await update.message.reply_text(r.text, disable_web_page_preview=True)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action, sid = q.data.split(":", 1)
    out = decide(store, int(sid), str(q.message.chat_id), action)
    await q.answer()
    if out.ask_reason:
        await q.message.reply_text(out.text)
    elif out.final:
        await q.edit_message_text(out.text)


async def on_startup(app: Application):
    # 重启后，正在追问中的卡片直接解锁「留下」，避免按钮永远不出现
    for item in store.asking_items(CH):
        app.job_queue.run_once(unlock, when=1, data=item.id)
    app.job_queue.run_repeating(tick, interval=config.TICK_SECONDS, first=3)
    me = await app.bot.get_me()
    log.info("Telegram bot @%s 已上线", me.username)


def main():
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("缺少 TELEGRAM_BOT_TOKEN，请在 .env 里配置")
    builder = Application.builder().token(config.TELEGRAM_BOT_TOKEN).post_init(on_startup)
    if config.TELEGRAM_PROXY:
        builder = builder.proxy(config.TELEGRAM_PROXY).get_updates_proxy(config.TELEGRAM_PROXY)
    app = builder.build()
    app.add_handler(CommandHandler(["start", "help", "list", "stats"], on_text))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling(allowed_updates=Update.ALL_TYPES)
