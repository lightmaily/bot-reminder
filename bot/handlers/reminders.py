from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import Database, ReminderRecord
from bot.handlers import edit_or_send, esc
from bot.handlers.wizard import show_step_schedule_type
from bot.keyboards import (
    back_home_kb,
    reminder_card_kb,
    reminder_delete_confirm_kb,
    reminder_reads_kb,
    reminders_groups_filter_kb,
    reminders_list_kb,
    truncate,
)
from bot.permissions import PermissionService
from bot.schedule_utils import (
    build_message_link,
    format_next_run_ru,
    format_schedule_ru,
    format_tz_short,
    get_next_run_time,
)
from bot.scheduler import ReminderScheduler
from bot.states import ReminderEdit

router = Router(name="reminders")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


async def render_reminder_card(
    target: CallbackQuery | Message,
    reminder: ReminderRecord,
    scheduler: ReminderScheduler,
) -> None:
    status_str = "🟢 Активно" if reminder.is_active else "⏸ На паузе"
    sched_str = format_schedule_ru(reminder.schedule_type, reminder.schedule_data)
    if reminder.is_active:
        next_dt = scheduler.get_job_next_run(reminder.id) or get_next_run_time(
            reminder.schedule_type, reminder.schedule_data, reminder.timezone
        )
        next_str = format_next_run_ru(next_dt, reminder.timezone)
    else:
        next_str = "отключено"

    text = (
        f"📌 <b>Напоминание #{reminder.id}</b> · {status_str}\n\n"
        f"🏢 <b>Группа:</b> {esc(reminder.group_title)}\n"
        f"💬 <b>Тема:</b> {esc(reminder.topic_name)}\n"
        f"🔁 <b>Расписание:</b> {esc(sched_str)}\n"
        f"🕒 <b>Часовой пояс:</b> {esc(format_tz_short(reminder.timezone))}\n"
        f"⏭ <b>Ближайшая отправка:</b> {esc(next_str)}\n"
        f"👁 <b>Кнопка «Прочитал(а)»:</b> {'Включена' if reminder.track_reads else 'Выключена'}\n\n"
        f"📝 <b>Текст:</b>\n<blockquote>{esc(reminder.text)}</blockquote>"
    )
    await edit_or_send(target, text, reply_markup=reminder_card_kb(reminder))


async def _render_group_reminders(
    target: CallbackQuery | Message,
    db: Database,
    chat_id: int,
    back_cb: str,
) -> None:
    group = await db.get_group(chat_id)
    group_title = group.title if group else str(chat_id)
    reminders = await db.list_reminders_for_chats([chat_id])

    if not reminders:
        text = (
            f"📋 <b>Напоминания · {esc(group_title)}</b>\n\n"
            "В этой группе пока нет напоминаний."
        )
        await edit_or_send(
            target,
            text,
            reply_markup=reminders_list_kb([], back_cb=back_cb, chat_id_for_create=chat_id),
        )
        return

    by_topic: dict[str, list[ReminderRecord]] = defaultdict(list)
    for r in reminders:
        by_topic[r.topic_name].append(r)

    lines = [f"📋 <b>Напоминания · {esc(group_title)}</b>", ""]
    for topic_name, items in by_topic.items():
        lines.append(f"💬 <b>{esc(topic_name)}</b>")
        for r in items:
            icon = "🟢" if r.is_active else "⏸"
            sched = format_schedule_ru(r.schedule_type, r.schedule_data)
            lines.append(f"  {icon} <b>{esc(sched)}</b> — {esc(truncate(r.text, 42))}")
        lines.append("")
    lines.append("Нажмите на напоминание ниже, чтобы изменить его, поставить на паузу или удалить:")
    await edit_or_send(
        target,
        "\n".join(lines),
        reply_markup=reminders_list_kb(reminders, back_cb=back_cb, chat_id_for_create=chat_id),
    )


@router.callback_query(F.data == "rem:list")
async def cb_rem_list(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    groups = await perms.get_admin_groups(bot, db, callback.from_user.id)
    if not groups:
        await edit_or_send(
            callback,
            "📋 <b>Мои напоминания</b>\n\nУ вас пока нет подключённых групп.",
            reply_markup=back_home_kb(),
        )
        return

    # If user manages only 1 group, open its reminders directly to save a click!
    if len(groups) == 1:
        await _render_group_reminders(callback, db, groups[0].chat_id, back_cb="menu:home")
        return

    chat_ids = [g.chat_id for g in groups]
    reminders = await db.list_reminders_for_chats(chat_ids)
    counts: dict[int, list[int]] = {cid: [0, 0] for cid in chat_ids}
    for r in reminders:
        counts[r.chat_id][1] += 1
        if r.is_active:
            counts[r.chat_id][0] += 1
    counts_tuple = {cid: (v[0], v[1]) for cid, v in counts.items()}

    text = (
        "📋 <b>Мои напоминания</b>\n\n"
        "Выберите группу (в скобках указано <i>активных / всего</i>) или откройте общий список:"
    )
    await edit_or_send(callback, text, reply_markup=reminders_groups_filter_kb(groups, counts_tuple))


@router.callback_query(F.data == "rem:all")
async def cb_rem_all(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
) -> None:
    await callback.answer()
    groups = await perms.get_admin_groups(bot, db, callback.from_user.id)
    chat_ids = [g.chat_id for g in groups]
    reminders = await db.list_reminders_for_chats(chat_ids)
    if not reminders:
        await edit_or_send(
            callback,
            "📋 <b>Все напоминания</b>\n\nПока нет ни одного напоминания.",
            reply_markup=reminders_list_kb([], back_cb="rem:list"),
        )
        return

    by_group: dict[str, list[ReminderRecord]] = defaultdict(list)
    for r in reminders:
        by_group[r.group_title].append(r)

    lines = ["📋 <b>Все напоминания</b>", ""]
    for group_title, items in by_group.items():
        lines.append(f"🏢 <b>{esc(group_title)}</b>")
        for r in items:
            icon = "🟢" if r.is_active else "⏸"
            sched = format_schedule_ru(r.schedule_type, r.schedule_data)
            lines.append(f"  {icon} [{esc(r.topic_name)}] <b>{esc(sched)}</b> — {esc(truncate(r.text, 34))}")
        lines.append("")
    lines.append("Нажмите на нужное напоминание, чтобы открыть карточку:")
    await edit_or_send(callback, "\n".join(lines), reply_markup=reminders_list_kb(reminders, back_cb="rem:list"))


@router.callback_query(F.data.startswith("rem:grp:"))
async def cb_rem_group(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
) -> None:
    await callback.answer()
    chat_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    if not await perms.is_group_admin(bot, db, chat_id, callback.from_user.id):
        await edit_or_send(callback, "⛔️ У вас нет прав администратора в этой группе.", reply_markup=back_home_kb())
        return
    groups = await perms.get_admin_groups(bot, db, callback.from_user.id)
    back_cb = "menu:home" if len(groups) <= 1 else "rem:list"
    await _render_group_reminders(callback, db, chat_id, back_cb=back_cb)


@router.callback_query(F.data.startswith("rem:card:"))
async def cb_rem_card(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await edit_or_send(callback, "❌ Напоминание не найдено.", reply_markup=back_home_kb())
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await edit_or_send(callback, "⛔️ У вас нет прав администратора в этой группе.", reply_markup=back_home_kb())
        return
    await render_reminder_card(callback, reminder, scheduler)


@router.callback_query(F.data.startswith("rem:toggle:"))
async def cb_rem_toggle(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    new_active = not reminder.is_active
    await db.set_reminder_active(reminder_id, new_active)
    updated = await db.get_reminder(reminder_id)
    assert updated is not None
    if new_active:
        scheduled = scheduler.schedule_reminder(updated)
        if not scheduled and updated.schedule_type == "once":
            await db.set_reminder_active(reminder_id, False)
            updated.is_active = False
            await callback.answer("⚠️ Дата этого разового напоминания уже прошла. Измените расписание.", show_alert=True)
        else:
            await callback.answer("▶️ Напоминание включено")
    else:
        scheduler.remove_reminder(reminder_id)
        await callback.answer("⏸ Поставлено на паузу")

    await render_reminder_card(callback, updated, scheduler)


@router.callback_query(F.data.startswith("rem:send_now:"))
async def cb_rem_send_now(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    try:
        await scheduler.send_reminder_now(reminder)
        await callback.answer("🚀 Отправлено в тему!", show_alert=True)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await callback.answer(f"❌ Ошибка отправки: {exc.message}", show_alert=True)


@router.callback_query(F.data.startswith("rem:edit_text:"))
async def cb_rem_edit_text(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    await callback.answer()
    await state.set_state(ReminderEdit.entering_new_text)
    await state.update_data(edit_reminder_id=reminder_id)
    text = (
        f"✏️ <b>Редактирование текста (#{reminder.id})</b>\n\n"
        f"Текущий текст:\n<blockquote>{esc(reminder.text)}</blockquote>\n\n"
        "Отправьте новый текст напоминания:"
    )
    await edit_or_send(callback, text, reply_markup=back_home_kb())


@router.message(ReminderEdit.entering_new_text)
async def msg_rem_new_text(
    message: Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
    state: FSMContext,
) -> None:
    new_text = (message.text or message.caption or "").strip()
    if not new_text or len(new_text) > 3500:
        await message.answer("❌ Текст должен быть от 1 до 3500 символов. Попробуйте ещё раз.")
        return
    data = await state.get_data()
    reminder_id: int = data["edit_reminder_id"]
    reminder = await db.get_reminder(reminder_id)
    await state.clear()
    if not reminder or not await perms.is_group_admin(bot, db, reminder.chat_id, message.from_user.id):  # type: ignore[union-attr]
        await message.answer("⛔️ Напоминание недоступно.", reply_markup=back_home_kb())
        return
    await db.update_reminder_text(reminder_id, new_text)
    updated = await db.get_reminder(reminder_id)
    assert updated is not None
    await message.answer("✅ Текст обновлён!")
    await render_reminder_card(message, updated, scheduler)


@router.callback_query(F.data.startswith("rem:edit_sched:"))
async def cb_rem_edit_sched(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    await callback.answer()
    await state.clear()
    await state.update_data(
        edit_reminder_id=reminder.id,
        chat_id=reminder.chat_id,
        group_title=reminder.group_title,
        thread_id=reminder.thread_id,
        topic_name=reminder.topic_name,
        text=reminder.text,
    )
    await show_step_schedule_type(callback, state)


@router.callback_query(F.data.startswith("rem:toggle_reads:"))
async def cb_rem_toggle_reads(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    new_val = not reminder.track_reads
    await db.set_reminder_track_reads(reminder_id, new_val)
    updated = await db.get_reminder(reminder_id)
    assert updated is not None
    await callback.answer("👁 Кнопка «Прочитал(а)» включена" if new_val else "👁 Кнопка «Прочитал(а)» выключена")
    await render_reminder_card(callback, updated, scheduler)


@router.callback_query(F.data.startswith("rem:reads:"))
async def cb_rem_reads(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Напоминание не найдено", show_alert=True)
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    await callback.answer()
    deliveries = await db.list_reminder_deliveries(reminder_id, limit=5)
    tz = ZoneInfo(reminder.timezone)

    lines = [
        f"👁 <b>Кто прочитал · Напоминание #{reminder.id}</b>",
        f"🏢 {esc(reminder.group_title)} → 💬 {esc(reminder.topic_name)}",
        "",
    ]

    if not deliveries:
        lines.append(
            "Пока нет отправленных сообщений с отслеживанием прочтений.\n\n"
            "<i>Когда напоминание отправится в тему, под ним появится кнопка «✅ Прочитал(а)» — "
            "здесь отобразится список всех, кто её нажал.</i>"
        )
    else:
        for idx, d in enumerate(deliveries, start=1):
            try:
                sent_str = datetime.fromisoformat(d.sent_at).astimezone(tz).strftime("%d.%m.%Y в %H:%M")
            except Exception:
                sent_str = d.sent_at
            link = build_message_link(d.chat_id, d.thread_id, d.message_id)
            header = f"📨 <b>Отправка #{idx}</b> ({sent_str})"
            if link:
                header += f' · <a href="{link}">открыть в теме</a>'
            lines.append(header)

            if not d.readers:
                lines.append("  <i>Пока никто не отметил прочтение</i>")
            else:
                lines.append(f"  Прочитали: <b>{len(d.readers)}</b>")
                for r_idx, reader in enumerate(d.readers, start=1):
                    try:
                        r_time = datetime.fromisoformat(reader.read_at).astimezone(tz).strftime("%d.%m %H:%M")
                    except Exception:
                        r_time = ""
                    uname = f" (@{esc(reader.username)})" if reader.username else ""
                    time_part = f" — <i>{r_time}</i>" if r_time else ""
                    lines.append(f"  {r_idx}. {esc(reader.full_name)}{uname}{time_part}")
            lines.append("")

    await edit_or_send(callback, "\n".join(lines), reply_markup=reminder_reads_kb(reminder.id))


@router.callback_query(F.data.startswith("rem:del_ask:"))
async def cb_rem_del_ask(callback: CallbackQuery, db: Database) -> None:
    await callback.answer()
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await edit_or_send(callback, "❌ Напоминание уже удалено.", reply_markup=back_home_kb())
        return
    text = (
        f"🗑 <b>Удалить напоминание #{reminder.id}?</b>\n\n"
        f"🏢 {esc(reminder.group_title)} → 💬 {esc(reminder.topic_name)}\n"
        f"<blockquote>{esc(truncate(reminder.text, 120))}</blockquote>\n\n"
        "Это действие нельзя отменить."
    )
    await edit_or_send(callback, text, reply_markup=reminder_delete_confirm_kb(reminder.id))


@router.callback_query(F.data.startswith("rem:del_yes:"))
async def cb_rem_del_yes(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
) -> None:
    reminder_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    reminder = await db.get_reminder(reminder_id)
    if not reminder:
        await callback.answer("Уже удалено")
        await edit_or_send(callback, "🗑 Напоминание удалено.", reply_markup=back_home_kb())
        return
    if not await perms.is_group_admin(bot, db, reminder.chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора", show_alert=True)
        return

    chat_id = reminder.chat_id
    scheduler.remove_reminder(reminder_id)
    await db.delete_reminder(reminder_id)
    await callback.answer("🗑 Напоминание удалено")

    groups = await perms.get_admin_groups(bot, db, callback.from_user.id)
    back_cb = "menu:home" if len(groups) <= 1 else "rem:list"
    await _render_group_reminders(callback, db, chat_id, back_cb=back_cb)
