import asyncio
import csv
import io
import logging
import os
from datetime import datetime

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters,
)

from database import db
from config import BOT_TOKEN, ADMIN_IDS

logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)


def is_admin(user_id):
    return user_id in ADMIN_IDS


def admin_required(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not is_admin(update.effective_user.id):
            await update.message.reply_text("⛔ Нет доступа.")
            return
        return await func(update, context)
    return wrapper


# ── УЧАСТНИКИ ────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id
    existing = db.get_participant(uid)
    if existing:
        if existing["status"] == "eliminated":
            await update.message.reply_text("😔 Ты выбыл из конкурса. Удачи в следующий раз!")
            return
        await update.message.reply_text(
            f"👋 Ты уже зарегистрирован!\n📌 Этап: *{existing['stage']}*\n✅ Статус: {existing['status']}",
            parse_mode="Markdown",
        )
        return
    anon_id = db.register_participant(uid, user.username or "")
    await update.message.reply_text(
        f"🎉 Добро пожаловать в конкурс!\n\n🔖 Твой анонимный ID: `{anon_id}`\n\n"
        f"Задания будут приходить сюда. Участники не знают друг друга.\n\nЖди первого задания! 🚀",
        parse_mode="Markdown",
    )
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_message(
                admin_id,
                f"👤 Новый участник: `{anon_id}`\nВсего: {db.count_participants()}",
                parse_mode="Markdown",
            )
        except Exception:
            pass


async def my_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    p = db.get_participant(uid)
    if not p:
        await update.message.reply_text("Ты не зарегистрирован. Нажми /start")
        return
    submissions = db.get_submissions_by_participant(uid)
    sub_text = ""
    for s in submissions:
        mark = "✅" if s["accepted"] == 1 else ("⏳" if s["accepted"] is None else "❌")
        sub_text += f"  {mark} Этап {s['stage']}: {s['submitted_at'][:10]}\n"
    await update.message.reply_text(
        f"📊 *Твой статус*\n\n🔖 ID: `{p['anon_id']}`\n📌 Этап: *{p['stage']}*\n"
        f"🏷 Статус: *{p['status']}*\n\n📝 *Сдачи:*\n{sub_text or '  Пусто'}",
        parse_mode="Markdown",
    )


async def handle_submission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    p = db.get_participant(uid)
    if not p:
        await update.message.reply_text("Сначала зарегистрируйся через /start")
        return
    if p["status"] == "eliminated":
        await update.message.reply_text("😔 Ты выбыл из конкурса.")
        return
    if p["status"] != "active":
        await update.message.reply_text("⏳ Ты пока не в активном этапе.")
        return

    stage = p["stage"]
    if db.has_submitted(uid, stage):
        await update.message.reply_text(f"⚠️ Ты уже сдал работу на этап {stage}. Ожидай результатов.")
        return

    content, file_id, content_type = "", None, "text"
    if update.message.text and not update.message.text.startswith("/"):
        content, content_type = update.message.text, "text"
    elif update.message.document:
        file_id = update.message.document.file_id
        content, content_type = update.message.document.file_name or "файл", "document"
    elif update.message.photo:
        file_id = update.message.photo[-1].file_id
        content, content_type = "фото", "photo"
    else:
        await update.message.reply_text("📎 Отправь текст, файл или фото.")
        return

    sub_id = db.save_submission(uid, stage, content, file_id, content_type)
    await update.message.reply_text(
        f"✅ *Работа принята!*\n📌 Этап: {stage}\n🕐 {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        parse_mode="Markdown",
    )

    caption = (
        f"📥 *Новая сдача!*\n🔖 ID: `{p['anon_id']}`\n📌 Этап: {stage}\n"
        f"ID сдачи: `{sub_id}`\n\n"
        f"/accept\_submission {sub_id}\n/reject\_submission {sub_id}"
    )
    for admin_id in ADMIN_IDS:
        try:
            if content_type == "text":
                await context.bot.send_message(admin_id, caption + f"\n\n📝 {content}", parse_mode="Markdown")
            elif content_type == "document":
                await context.bot.send_document(admin_id, file_id, caption=caption, parse_mode="Markdown")
            elif content_type == "photo":
                await context.bot.send_photo(admin_id, file_id, caption=caption, parse_mode="Markdown")
        except Exception as e:
            logger.error(e)


# ── АДМИН ─────────────────────────────────────────────────────────────────────

@admin_required
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = db.get_stats()
    keyboard = [
        [InlineKeyboardButton("📢 Разослать задание", callback_data="admin_send_task")],
        [InlineKeyboardButton("📋 Список участников", callback_data="admin_list")],
        [InlineKeyboardButton("📥 Непроверенные сдачи", callback_data="admin_submissions")],
        [InlineKeyboardButton("➡️ Следующий этап", callback_data="admin_next_stage")],
        [InlineKeyboardButton("❌ Убрать участника", callback_data="admin_eliminate")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton("📤 Выгрузить CSV", callback_data="admin_export")],
    ]
    await update.message.reply_text(
        f"🎛 *Панель управления*\n\n👥 Всего: {stats['total']}\n✅ Активных: {stats['active']}\n"
        f"❌ Выбыло: {stats['eliminated']}\n📌 Этап: *{stats['current_stage']}*\n"
        f"📥 Сдач на этапе: {stats['submissions_current']}",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
    )


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    uid = query.from_user.id
    if not is_admin(uid):
        return
    data = query.data

    if data == "admin_stats":
        stats = db.get_stats()
        await query.edit_message_text(
            f"📊 *Статистика*\n\n👥 Всего: {stats['total']}\n✅ Активных: {stats['active']}\n"
            f"❌ Выбыло: {stats['eliminated']}\n📌 Этап: *{stats['current_stage']}*\n"
            f"📥 Всего сдач: {stats['total_submissions']}\n✅ Принято: {stats['accepted']}\n"
            f"⏳ На проверке: {stats['pending']}\n❌ Отклонено: {stats['rejected']}",
            parse_mode="Markdown",
        )
    elif data == "admin_list":
        participants = db.get_all_participants()
        text = "👥 *Список участников:*\n\n"
        for p in participants[:50]:
            icon = "✅" if p["status"] == "active" else "❌"
            text += f"{icon} `{p['anon_id']}` — этап {p['stage']}\n"
        if len(participants) > 50:
            text += f"\n...и ещё {len(participants) - 50}"
        await query.edit_message_text(text, parse_mode="Markdown")
    elif data == "admin_send_task":
        await query.edit_message_text(
            "📢 Используй команду:\n`/send_task Текст задания...`",
            parse_mode="Markdown",
        )
    elif data == "admin_submissions":
        submissions = db.get_pending_submissions()
        if not submissions:
            await query.edit_message_text("📭 Нет непроверенных работ.")
            return
        text = f"📥 *Непроверенных: {len(submissions)}*\n\n"
        for s in submissions[:20]:
            text += f"ID `{s['id']}` | `{s['anon_id']}` | Этап {s['stage']}\n/accept\_submission {s['id']} | /reject\_submission {s['id']}\n\n"
        await query.edit_message_text(text, parse_mode="Markdown")
    elif data == "admin_next_stage":
        current = db.get_current_stage()
        kb = [[
            InlineKeyboardButton("✅ Подтвердить", callback_data=f"confirm_next_{current}"),
            InlineKeyboardButton("❌ Отмена", callback_data="admin_cancel"),
        ]]
        await query.edit_message_text(
            f"➡️ Перейти на этап *{current + 1}*?\n\nВсе активные участники перейдут.",
            reply_markup=InlineKeyboardMarkup(kb),
            parse_mode="Markdown",
        )
    elif data.startswith("confirm_next_"):
        new = db.advance_stage()
        await query.edit_message_text(f"✅ Этап переведён! Теперь этап *{new}*. Активных: {db.count_active()}", parse_mode="Markdown")
    elif data == "admin_eliminate":
        await query.edit_message_text("❌ Используй:\n`/eliminate <anon_id>`", parse_mode="Markdown")
    elif data == "admin_export":
        participants = db.get_all_participants()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["anon_id", "stage", "status", "registered_at"])
        for p in participants:
            writer.writerow([p["anon_id"], p["stage"], p["status"], p["registered_at"]])
        output.seek(0)
        bio = io.BytesIO(output.getvalue().encode("utf-8-sig"))
        bio.name = f"participants_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        await context.bot.send_document(uid, bio, caption="📊 Список участников")
        await query.edit_message_text("✅ CSV отправлен!")
    elif data == "admin_cancel":
        await query.edit_message_text("❌ Отменено.")


@admin_required
async def send_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Укажи текст: `/send_task Текст...`", parse_mode="Markdown")
        return
    task_text = " ".join(context.args)
    stage = db.get_current_stage()
    participants = db.get_active_participants()
    await update.message.reply_text(f"📢 Рассылаю {len(participants)} участникам...")
    sent, failed = 0, 0
    for p in participants:
        try:
            await context.bot.send_message(
                p["telegram_id"],
                f"📋 *Задание — Этап {stage}*\n\n{task_text}\n\n📤 Отправь работу прямо сюда.",
                parse_mode="Markdown",
            )
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            failed += 1
    await update.message.reply_text(f"✅ Отправлено: {sent}\n❌ Ошибок: {failed}")


@admin_required
async def accept_submission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Укажи ID: `/accept_submission <id>`", parse_mode="Markdown")
        return
    result = db.update_submission_status(int(context.args[0]), accepted=True)
    if not result:
        await update.message.reply_text("❌ Не найдено.")
        return
    try:
        await context.bot.send_message(result["telegram_id"], f"✅ *Работа принята!*\nЭтап: {result['stage']}", parse_mode="Markdown")
    except Exception:
        pass
    await update.message.reply_text(f"✅ Сдача `{context.args[0]}` принята.", parse_mode="Markdown")


@admin_required
async def reject_submission(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Укажи ID: `/reject_submission <id> [причина]`", parse_mode="Markdown")
        return
    sub_id = int(context.args[0])
    reason = " ".join(context.args[1:]) if len(context.args) > 1 else "Не указана"
    result = db.update_submission_status(sub_id, accepted=False)
    if not result:
        await update.message.reply_text("❌ Не найдено.")
        return
    try:
        await context.bot.send_message(
            result["telegram_id"],
            f"❌ *Работа отклонена*\nЭтап: {result['stage']}\nПричина: {reason}\n\nПересдай работу.",
            parse_mode="Markdown",
        )
    except Exception:
        pass
    await update.message.reply_text(f"❌ Сдача `{sub_id}` отклонена.", parse_mode="Markdown")


@admin_required
async def eliminate_participant(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Укажи ID: `/eliminate <anon_id>`", parse_mode="Markdown")
        return
    anon_id = context.args[0].upper()
    reason = " ".join(context.args[1:]) if len(context.args) > 1 else ""
    result = db.eliminate_participant(anon_id)
    if not result:
        await update.message.reply_text(f"❌ Участник `{anon_id}` не найден.", parse_mode="Markdown")
        return
    try:
        msg = "😔 *Ты выбыл из конкурса.*\nСпасибо за участие!"
        if reason:
            msg += f"\nПричина: {reason}"
        await context.bot.send_message(result["telegram_id"], msg, parse_mode="Markdown")
    except Exception:
        pass
    await update.message.reply_text(f"✅ `{anon_id}` выбыл.", parse_mode="Markdown")


@admin_required
async def eliminate_losers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stage = db.get_current_stage()
    losers = db.get_participants_without_submission(stage)
    if not losers:
        await update.message.reply_text(f"✅ Все сдали на этапе {stage}.")
        return
    kb = [[
        InlineKeyboardButton(f"❌ Убрать {len(losers)} чел.", callback_data=f"confirm_eliminate_losers_{stage}"),
        InlineKeyboardButton("Отмена", callback_data="admin_cancel"),
    ]]
    ids = ", ".join([p["anon_id"] for p in losers[:20]])
    await update.message.reply_text(
        f"⚠️ Не сдали на этапе {stage}: *{len(losers)} чел.*\n{ids}{'...' if len(losers) > 20 else ''}",
        reply_markup=InlineKeyboardMarkup(kb),
        parse_mode="Markdown",
    )


async def confirm_eliminate_losers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if not is_admin(query.from_user.id):
        return
    stage = int(query.data.split("_")[-1])
    losers = db.get_participants_without_submission(stage)
    for p in losers:
        db.eliminate_participant(p["anon_id"])
        try:
            await context.bot.send_message(p["telegram_id"], "😔 Ты выбыл — не сдал работу вовремя.")
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await query.edit_message_text(f"✅ Убрано {len(losers)} участников.")


@admin_required
async def broadcast_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Укажи текст: `/broadcast Текст...`", parse_mode="Markdown")
        return
    text = " ".join(context.args)
    participants = db.get_active_participants()
    sent = 0
    for p in participants:
        try:
            await context.bot.send_message(p["telegram_id"], f"📢 *Объявление:*\n\n{text}", parse_mode="Markdown")
            sent += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass
    await update.message.reply_text(f"✅ Отправлено {sent} участникам.")


@admin_required
async def next_stage_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    old = db.get_current_stage()
    new = db.advance_stage()
    await update.message.reply_text(f"✅ Этап {old} → {new}. Активных: {db.count_active()}")


@admin_required
async def quick_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    s = db.get_stats()
    await update.message.reply_text(
        f"📊 Участников: {s['total']} | Активных: {s['active']} | Этап: {s['current_stage']} | Сдач: {s['submissions_current']}"
    )


def main():
    db.init()
    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", my_status))
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CommandHandler("send_task", send_task))
    app.add_handler(CommandHandler("broadcast", broadcast_message))
    app.add_handler(CommandHandler("accept_submission", accept_submission))
    app.add_handler(CommandHandler("reject_submission", reject_submission))
    app.add_handler(CommandHandler("eliminate", eliminate_participant))
    app.add_handler(CommandHandler("eliminate_losers", eliminate_losers))
    app.add_handler(CommandHandler("next_stage", next_stage_cmd))
    app.add_handler(CommandHandler("stats", quick_stats))

    app.add_handler(CallbackQueryHandler(confirm_eliminate_losers, pattern=r"^confirm_eliminate_losers_"))
    app.add_handler(CallbackQueryHandler(admin_callback, pattern=r"^admin_|^confirm_next_"))
    app.add_handler(MessageHandler(filters.TEXT | filters.Document.ALL | filters.PHOTO, handle_submission))

    logger.info("Bot started!")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()