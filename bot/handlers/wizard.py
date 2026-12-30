from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import Database
from bot.handlers import edit_or_send, esc
from bot.keyboards import (
    back_home_kb,
    reminder_card_kb,
    wizard_confirm_kb,
    wizard_groups_kb,
    wizard_interval_kb,
    wizard_monthly_day_kb,
    wizard_once_date_kb,
    wizard_schedule_type_kb,
    wizard_text_kb,
    wizard_time_presets_kb,
    wizard_topics_kb,
    wizard_weekdays_kb,
)
from bot.permissions import PermissionService
from bot.schedule_utils import (
    WEEKDAYS_RU,
    format_next_run_ru,
    format_schedule_ru,
    format_tz_short,
    get_next_run_time,
    parse_datetime_str,
    parse_interval_str,
    parse_multiple_times_str,
    parse_time_str,
    parse_topic_link,
)
from bot.scheduler import ReminderScheduler
from bot.states import ReminderWizard

router = Router(name="wizard")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


# ---------- Helper renderers ----------


async def show_step_group(
    target: CallbackQuery | Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    user_id = target.from_user.id  # type: ignore[union-attr]
    groups = await perms.get_admin_groups(bot, db, user_id)
    await state.set_state(ReminderWizard.choosing_group)

    if not groups:
        text = (
            "➕ <b>Новое напоминание · Шаг 1 из 5</b>\n\n"
            "Пока нет подключённых групп, где вы администратор.\n"
            "Добавьте бота в нужную группу и назначьте его админом — группа появится здесь автоматически."
        )
    else:
        text = (
            "➕ <b>Новое напоминание · Шаг 1 из 5</b>\n\n"
            "🏢 <b>Выберите группу</b>, в которую нужно отправлять напоминание:"
        )
    await edit_or_send(target, text, reply_markup=wizard_groups_kb(groups))


async def show_step_topic(
    target: CallbackQuery | Message,
    db: Database,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    chat_id: int = data["chat_id"]
    group_title: str = data["group_title"]
    topics = await db.list_topics(chat_id)
    await state.set_state(ReminderWizard.choosing_topic)

    text = (
        "➕ <b>Новое напоминание · Шаг 2 из 5</b>\n"
        f"🏢 Группа: <b>{esc(group_title)}</b>\n\n"
        "💬 <b>Выберите тему</b> (топик):\n\n"
        "<i>Если нужной темы ещё нет в списке — напишите в ней <code>/topic Название</code> "
        "и нажмите «🔄 Обновить темы», либо добавьте её по ссылке.</i>"
    )
    await edit_or_send(target, text, reply_markup=wizard_topics_kb(topics))


async def show_step_text(target: CallbackQuery | Message, state: FSMContext) -> None:
    data = await state.get_data()
    await state.set_state(ReminderWizard.entering_text)
    text = (
        "➕ <b>Новое напоминание · Шаг 3 из 5</b>\n"
        f"🏢 Группа: <b>{esc(data['group_title'])}</b>\n"
        f"💬 Тема: <b>{esc(data['topic_name'])}</b>\n\n"
        "📝 <b>Напишите текст напоминания</b> (можно с эмодзи и переносами строк):"
    )
    await edit_or_send(target, text, reply_markup=wizard_text_kb(data.get("is_forum", True)))


async def show_step_schedule_type(target: CallbackQuery | Message, state: FSMContext) -> None:
    data = await state.get_data()
    is_editing = bool(data.get("edit_reminder_id"))
    await state.set_state(ReminderWizard.choosing_schedule_type)

    if is_editing:
        header = "🔁 <b>Изменение расписания</b>\n"
    else:
        header = (
            "➕ <b>Новое напоминание · Шаг 4 из 5</b>\n"
            f"🏢 Группа: <b>{esc(data['group_title'])}</b>\n"
            f"💬 Тема: <b>{esc(data['topic_name'])}</b>\n"
        )

    text = header + "\n⏰ <b>Как часто отправлять напоминание?</b> Выберите вариант:"
    await edit_or_send(target, text, reply_markup=wizard_schedule_type_kb(is_editing=is_editing))


async def show_step_time(
    target: CallbackQuery | Message,
    db: Database,
    state: FSMContext,
    subtitle: str,
    back_cb: str = "wiz:back:freq",
    multi: bool = True,
) -> None:
    user_id = target.from_user.id  # type: ignore[union-attr]
    tz_name = await db.get_user_timezone(user_id)
    data = await state.get_data()
    selected_times: list[str] = sorted(set(data.get("selected_times", [])))
    await state.update_data(time_subtitle=subtitle, time_back_cb=back_cb, time_multi=multi)
    await state.set_state(ReminderWizard.entering_time)

    if multi:
        chosen = ", ".join(selected_times) if selected_times else "пока не выбрано"
        hint = (
            f"Выбранное время: <b>{chosen}</b>\n\n"
            "Можно выбрать <b>одно или несколько времён в день</b> кнопками ниже (и нажать <b>«➡️ Готово»</b>), "
            "либо отправить текстом через запятую, например:\n"
            "<code>09:30</code> или <code>09:00, 14:30, 19:00</code>"
        )
    else:
        hint = "Нажмите на быструю кнопку или введите точное время в формате <code>ЧЧ:ММ</code> (например <code>09:30</code>):"

    text = (
        "🕒 <b>Выберите время отправки</b>\n"
        f"{subtitle}\n"
        f"Часовой пояс: <i>{esc(format_tz_short(tz_name))}</i>\n\n"
        f"{hint}"
    )
    await edit_or_send(
        target,
        text,
        reply_markup=wizard_time_presets_kb(back_cb=back_cb, selected_times=selected_times, multi=multi),
    )


async def show_step_confirm(
    target: CallbackQuery | Message,
    db: Database,
    state: FSMContext,
) -> None:
    user_id = target.from_user.id  # type: ignore[union-attr]
    data = await state.get_data()
    tz_name = await db.get_user_timezone(user_id)
    schedule_type: str = data["schedule_type"]
    schedule_data: dict[str, Any] = data["schedule_data"]
    is_editing = bool(data.get("edit_reminder_id"))

    sched_label = format_schedule_ru(schedule_type, schedule_data)
    next_dt = get_next_run_time(schedule_type, schedule_data, tz_name)
    next_label = format_next_run_ru(next_dt, tz_name)

    await state.set_state(ReminderWizard.confirming)
    title = "🔁 <b>Подтверждение нового расписания</b>" if is_editing else "✅ <b>Новое напоминание · Шаг 5 из 5</b>"
    text = (
        f"{title}\n\n"
        f"🏢 <b>Группа:</b> {esc(data['group_title'])}\n"
        f"💬 <b>Тема:</b> {esc(data['topic_name'])}\n"
        f"🔁 <b>Расписание:</b> {esc(sched_label)}\n"
        f"🕒 <b>Часовой пояс:</b> {esc(format_tz_short(tz_name))}\n"
        f"⏭ <b>Ближайшая отправка:</b> {esc(next_label)}\n\n"
        f"📝 <b>Текст напоминания:</b>\n"
        f"<blockquote>{esc(data['text'])}</blockquote>"
    )
    await edit_or_send(target, text, reply_markup=wizard_confirm_kb(is_editing=is_editing))


# ---------- Step 1: Group ----------


@router.callback_query(F.data == "wiz:start")
async def cb_wiz_start(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    await show_step_group(callback, bot, db, perms, state)


@router.callback_query(F.data.startswith("wiz:grp_direct:"))
async def cb_wiz_grp_direct(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    chat_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    await _select_group(callback, bot, db, perms, state, chat_id)


@router.callback_query(F.data.startswith("wiz:grp:"))
async def cb_wiz_select_group(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await callback.answer()
    chat_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    await _select_group(callback, bot, db, perms, state, chat_id)


async def _select_group(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
    chat_id: int,
) -> None:
    if not await perms.is_group_admin(bot, db, chat_id, callback.from_user.id):
        await edit_or_send(callback, "⛔️ У вас нет прав администратора в этой группе.", reply_markup=back_home_kb())
        return
    group = await db.get_group(chat_id)
    if not group:
        await edit_or_send(callback, "❌ Группа не найдена.", reply_markup=back_home_kb())
        return

    await state.update_data(
        chat_id=group.chat_id,
        group_title=group.title,
        is_forum=group.is_forum,
    )
    if not group.is_forum:
        await state.update_data(thread_id=0, topic_name="Основной чат")
        await show_step_text(callback, state)
    else:
        await show_step_topic(callback, db, state)


# ---------- Step 2: Topic ----------


@router.callback_query(F.data == "wiz:topic_refresh")
async def cb_wiz_topic_refresh(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer("Список тем обновлён")
    await show_step_topic(callback, db, state)


@router.callback_query(F.data == "wiz:topic_link")
async def cb_wiz_topic_link(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(ReminderWizard.entering_topic_link)
    text = (
        "🔗 <b>Добавление темы по ссылке</b>\n\n"
        "Скопируйте в группе ссылку на нужную тему или на любое сообщение внутри неё "
        "(вида <code>https://t.me/c/1234567890/42</code>) и отправьте сюда.\n\n"
        "<i>Можно сразу указать название через пробел:</i>\n"
        "<code>https://t.me/c/1234567890/42 Планёрки</code>"
    )
    await edit_or_send(callback, text, reply_markup=wizard_text_kb(is_forum=True))


@router.message(ReminderWizard.entering_topic_link)
async def msg_wiz_topic_link(message: Message, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    expected_chat_id: int = data["chat_id"]
    raw = (message.text or "").strip()
    parsed = parse_topic_link(raw)
    if not parsed:
        await message.answer(
            "❌ Не удалось распознать ссылку вида <code>https://t.me/c/...</code>. Попробуйте ещё раз.",
            parse_mode="HTML",
        )
        return
    link_chat_id, thread_id = parsed
    if link_chat_id != expected_chat_id:
        await message.answer("⚠️ Эта ссылка относится к другой группе. Скопируйте ссылку из выбранной группы.")
        return

    parts = raw.split(maxsplit=1)
    custom_name = parts[1].strip() if len(parts) > 1 else ""
    existing = await db.get_topic(expected_chat_id, thread_id)
    if custom_name:
        topic_name = custom_name
    elif existing:
        topic_name = existing.name
    else:
        topic_name = "General (Основная)" if thread_id == 0 else f"Тема #{thread_id}"

    await db.upsert_topic(expected_chat_id, thread_id, topic_name, overwrite_name=bool(custom_name))
    await state.update_data(thread_id=thread_id, topic_name=topic_name)
    await show_step_text(message, state)


@router.callback_query(F.data.startswith("wiz:topic:"))
async def cb_wiz_select_topic(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer()
    thread_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    data = await state.get_data()
    topic = await db.get_topic(data["chat_id"], thread_id)
    topic_name = topic.name if topic else ("General (Основная)" if thread_id == 0 else f"Тема #{thread_id}")
    await state.update_data(thread_id=thread_id, topic_name=topic_name)
    await show_step_text(callback, state)


# ---------- Step 3: Text ----------


@router.message(ReminderWizard.entering_text)
async def msg_wiz_text(message: Message, state: FSMContext) -> None:
    text = (message.text or message.caption or "").strip()
    if not text:
        await message.answer("❌ Пожалуйста, отправьте текстовое сообщение для напоминания.")
        return
    if len(text) > 3500:
        await message.answer("❌ Текст слишком длинный (максимум 3500 символов). Сократите немного.")
        return
    await state.update_data(text=text)
    await show_step_schedule_type(message, state)


# ---------- Step 4: Schedule Type & Details ----------


@router.callback_query(F.data.startswith("wiz:freq:"))
async def cb_wiz_freq(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer()
    freq = callback.data.split(":")[2]  # type: ignore[union-attr]
    await state.update_data(schedule_type=freq)

    if freq == "daily":
        await state.update_data(selected_times=[])
        await show_step_time(callback, db, state, subtitle="📅 Режим: <b>Каждый день</b>", multi=True)
        return

    if freq == "weekly":
        await state.update_data(selected_weekdays=[], every_weeks=1, selected_times=[])
        await state.set_state(ReminderWizard.choosing_weekdays)
        text = (
            "🗓 <b>По дням недели</b>\n\n"
            "Отметьте нужные дни недели (например, только Пт или Пн/Ср/Пт) и частоту повтора "
            "(каждую неделю или раз в 2–4 недели), затем нажмите <b>«➡️ Выбрать время»</b>:"
        )
        await edit_or_send(callback, text, reply_markup=wizard_weekdays_kb(set(), every_weeks=1))
        return

    if freq == "monthly":
        await state.update_data(selected_times=[])
        await state.set_state(ReminderWizard.entering_monthly_day)
        text = (
            "📆 <b>Раз в месяц</b>\n\n"
            "Выберите число месяца кнопкой или отправьте число от <code>1</code> до <code>31</code>:"
        )
        await edit_or_send(callback, text, reply_markup=wizard_monthly_day_kb())
        return

    if freq == "interval":
        await state.set_state(ReminderWizard.entering_interval)
        text = (
            "⏱ <b>Каждые N часов / дней / минут</b>\n\n"
            "Выберите готовый интервал или напишите свой, например:\n"
            "• <code>3ч</code> (каждые 3 часа)\n"
            "• <code>45м</code> (каждые 45 минут)\n"
            "• <code>5д</code> (каждые 5 дней)"
        )
        await edit_or_send(callback, text, reply_markup=wizard_interval_kb())
        return

    if freq == "once":
        tz_name = await db.get_user_timezone(callback.from_user.id)
        await state.set_state(ReminderWizard.entering_once_datetime)
        text = (
            "1️⃣ <b>Одноразовое напоминание</b>\n"
            f"Часовой пояс: <i>{esc(format_tz_short(tz_name))}</i>\n\n"
            "Нажмите <b>«Сегодня»</b> или <b>«Завтра»</b>, либо введите дату и время вручную:\n"
            "• <code>31.12.2026 10:00</code>\n"
            "• <code>31.12 18:30</code>"
        )
        await edit_or_send(callback, text, reply_markup=wizard_once_date_kb())
        return


# --- Weekly ---


async def _render_weekdays_step(callback: CallbackQuery, selected: set[int], every_weeks: int) -> None:
    chosen_str = ", ".join(WEEKDAYS_RU[d] for d in sorted(selected)) if selected else "пока не выбраны"
    freq_str = "каждую неделю" if every_weeks == 1 else f"раз в {every_weeks} нед."
    text = (
        "🗓 <b>По дням недели</b>\n\n"
        f"Дни: <b>{chosen_str}</b>\n"
        f"Повтор: <b>{freq_str}</b>\n\n"
        "Отметьте нужные дни и нажмите <b>«➡️ Выбрать время»</b>:"
    )
    await edit_or_send(callback, text, reply_markup=wizard_weekdays_kb(selected, every_weeks=every_weeks))


@router.callback_query(F.data.startswith("wiz:wday:"))
async def cb_wiz_toggle_weekday(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    day_idx = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    data = await state.get_data()
    selected = set(data.get("selected_weekdays", []))
    every_weeks = int(data.get("every_weeks", 1))
    if day_idx in selected:
        selected.remove(day_idx)
    else:
        selected.add(day_idx)
    await state.update_data(selected_weekdays=sorted(selected))
    await _render_weekdays_step(callback, selected, every_weeks)


@router.callback_query(F.data.startswith("wiz:wfreq:"))
async def cb_wiz_week_freq(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    every_weeks = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    data = await state.get_data()
    selected = set(data.get("selected_weekdays", []))
    await state.update_data(every_weeks=every_weeks)
    await _render_weekdays_step(callback, selected, every_weeks)


@router.callback_query(F.data.startswith("wiz:wpreset:"))
async def cb_wiz_weekday_preset(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    preset = callback.data.split(":")[2]  # type: ignore[union-attr]
    mapping = {
        "weekdays": [0, 1, 2, 3, 4],
        "weekend": [5, 6],
        "all": [0, 1, 2, 3, 4, 5, 6],
    }
    selected = set(mapping.get(preset, []))
    data = await state.get_data()
    every_weeks = int(data.get("every_weeks", 1))
    await state.update_data(selected_weekdays=sorted(selected))
    await _render_weekdays_step(callback, selected, every_weeks)


@router.callback_query(F.data == "wiz:wdays_done")
async def cb_wiz_wdays_done(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    selected = sorted(set(data.get("selected_weekdays", [])))
    every_weeks = int(data.get("every_weeks", 1))
    if not selected:
        await callback.answer("Выберите хотя бы один день недели", show_alert=True)
        return
    await callback.answer()
    days_label = ", ".join(WEEKDAYS_RU[d] for d in selected)
    freq_label = "каждую неделю" if every_weeks == 1 else f"раз в {every_weeks} нед."
    await show_step_time(
        callback,
        db,
        state,
        subtitle=f"🗓 Дни: <b>{days_label}</b> ({freq_label})",
        back_cb="wiz:freq:weekly",
        multi=True,
    )


# --- Monthly ---


@router.callback_query(F.data.startswith("wiz:mday:"))
async def cb_wiz_monthly_preset(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer()
    raw_day = callback.data.split(":")[2]  # type: ignore[union-attr]
    day_val: int | str = "last" if raw_day == "last" else int(raw_day)
    await state.update_data(monthly_day=day_val)
    label = "последний день месяца" if day_val == "last" else f"{day_val}-е число каждого месяца"
    await show_step_time(callback, db, state, subtitle=f"📆 День: <b>{label}</b>", back_cb="wiz:freq:monthly")


@router.message(ReminderWizard.entering_monthly_day)
async def msg_wiz_monthly_day(message: Message, db: Database, state: FSMContext) -> None:
    raw = (message.text or "").strip().lower()
    if raw in {"последний", "last"}:
        day_val: int | str = "last"
        label = "последний день месяца"
    elif raw.isdigit() and 1 <= int(raw) <= 31:
        day_val = int(raw)
        label = f"{day_val}-е число каждого месяца"
    else:
        await message.answer("❌ Введите число от <code>1</code> до <code>31</code> (или нажмите кнопку выше).", parse_mode="HTML")
        return
    await state.update_data(monthly_day=day_val)
    await show_step_time(message, db, state, subtitle=f"📆 День: <b>{label}</b>", back_cb="wiz:freq:monthly")


# --- Interval ---


@router.callback_query(F.data.startswith("wiz:intv:"))
async def cb_wiz_interval_preset(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer()
    _, _, unit, val_s = callback.data.split(":")  # type: ignore[union-attr]
    await state.update_data(
        schedule_type="interval",
        schedule_data={"unit": unit, "value": int(val_s)},
    )
    await show_step_confirm(callback, db, state)


@router.message(ReminderWizard.entering_interval)
async def msg_wiz_interval(message: Message, db: Database, state: FSMContext) -> None:
    parsed = parse_interval_str(message.text or "")
    if not parsed:
        await message.answer(
            "❌ Не удалось распознать интервал.\n"
            "Примеры: <code>30м</code> (от 5 мин), <code>4ч</code>, <code>2д</code>.",
            parse_mode="HTML",
        )
        return
    unit, value = parsed
    await state.update_data(
        schedule_type="interval",
        schedule_data={"unit": unit, "value": value},
    )
    await show_step_confirm(message, db, state)


# --- Once ---


@router.callback_query(F.data.startswith("wiz:once_day:"))
async def cb_wiz_once_day(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await callback.answer()
    choice = callback.data.split(":")[2]  # type: ignore[union-attr]
    tz_name = await db.get_user_timezone(callback.from_user.id)
    now = datetime.now(ZoneInfo(tz_name))
    target_date = now.date() if choice == "today" else (now + timedelta(days=1)).date()
    await state.update_data(once_date=target_date.isoformat())
    label = "Сегодня" if choice == "today" else "Завтра"
    await show_step_time(
        callback,
        db,
        state,
        subtitle=f"1️⃣ Дата: <b>{label} ({target_date.strftime('%d.%m.%Y')})</b>",
        back_cb="wiz:freq:once",
        multi=False,
    )


@router.message(ReminderWizard.entering_once_datetime)
async def msg_wiz_once_datetime(message: Message, db: Database, state: FSMContext) -> None:
    tz_name = await db.get_user_timezone(message.from_user.id)  # type: ignore[union-attr]
    dt = parse_datetime_str(message.text or "", tz_name)
    if dt is None:
        await message.answer(
            "❌ Неверный формат даты и времени.\n"
            "Введите, например: <code>31.12.2026 10:00</code> или <code>31.12 18:30</code>.",
            parse_mode="HTML",
        )
        return
    if dt <= datetime.now(ZoneInfo(tz_name)):
        await message.answer("⚠️ Это время уже прошло. Укажите дату и время в будущем.")
        return
    await state.update_data(
        schedule_type="once",
        schedule_data={"run_at": dt.isoformat()},
    )
    await show_step_confirm(message, db, state)


# --- Time entry (shared by daily, weekly, monthly, once+preset) ---


async def _apply_times_and_confirm(
    target: CallbackQuery | Message,
    db: Database,
    state: FSMContext,
    times: list[str],
) -> None:
    data = await state.get_data()
    sched_type: str = data["schedule_type"]
    user_id = target.from_user.id  # type: ignore[union-attr]
    tz_name = await db.get_user_timezone(user_id)
    times_sorted = sorted(set(times))
    if not times_sorted:
        return

    if sched_type == "daily":
        schedule_data: dict[str, Any] = {"times": times_sorted}
    elif sched_type == "weekly":
        every_weeks = int(data.get("every_weeks", 1))
        schedule_data = {
            "days": data["selected_weekdays"],
            "times": times_sorted,
            "every_weeks": every_weeks,
        }
        if every_weeks > 1:
            schedule_data["anchor_date"] = datetime.now(ZoneInfo(tz_name)).isoformat()
    elif sched_type == "monthly":
        schedule_data = {"day": data["monthly_day"], "times": times_sorted}
    elif sched_type == "once":
        hm = parse_time_str(times_sorted[0])
        if hm is None:
            return
        hour, minute = hm
        tz = ZoneInfo(tz_name)
        date_obj = datetime.fromisoformat(data["once_date"]).date()
        dt = datetime(date_obj.year, date_obj.month, date_obj.day, hour, minute, tzinfo=tz)
        if dt <= datetime.now(tz):
            msg = "⚠️ Это время уже прошло. Выберите более позднее время."
            if isinstance(target, CallbackQuery):
                await target.answer(msg, show_alert=True)
            else:
                await target.answer(msg)
            return
        schedule_data = {"run_at": dt.isoformat()}
    else:
        return

    await state.update_data(schedule_data=schedule_data)
    await show_step_confirm(target, db, state)


@router.callback_query(ReminderWizard.entering_time, F.data.startswith("wiz:time:"))
async def cb_wiz_time_preset(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    hhmm = callback.data.split(":")[2]  # type: ignore[union-attr]
    time_str = f"{hhmm[:2]}:{hhmm[2:]}"
    data = await state.get_data()
    multi = bool(data.get("time_multi", True))

    if not multi:
        await _apply_times_and_confirm(callback, db, state, [time_str])
        try:
            await callback.answer()
        except Exception:
            pass
        return

    selected = set(data.get("selected_times", []))
    if time_str in selected:
        selected.remove(time_str)
    else:
        selected.add(time_str)
    await state.update_data(selected_times=sorted(selected))
    await callback.answer()
    await show_step_time(
        callback,
        db,
        state,
        subtitle=data.get("time_subtitle", ""),
        back_cb=data.get("time_back_cb", "wiz:back:freq"),
        multi=True,
    )


@router.callback_query(ReminderWizard.entering_time, F.data.startswith("wiz:tpreset:"))
async def cb_wiz_time_multi_preset(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    preset = callback.data.split(":")[2]  # type: ignore[union-attr]
    data = await state.get_data()
    if preset == "2":
        selected = ["09:00", "18:00"]
    elif preset == "3":
        selected = ["09:00", "14:00", "19:00"]
    else:
        selected = []
    await state.update_data(selected_times=selected)
    await callback.answer()
    await show_step_time(
        callback,
        db,
        state,
        subtitle=data.get("time_subtitle", ""),
        back_cb=data.get("time_back_cb", "wiz:back:freq"),
        multi=True,
    )


@router.callback_query(ReminderWizard.entering_time, F.data == "wiz:times_done")
async def cb_wiz_times_done(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    selected: list[str] = sorted(set(data.get("selected_times", [])))
    if not selected:
        await callback.answer("Выберите хотя бы одно время", show_alert=True)
        return
    await callback.answer()
    await _apply_times_and_confirm(callback, db, state, selected)


@router.message(ReminderWizard.entering_time)
async def msg_wiz_time(message: Message, db: Database, state: FSMContext) -> None:
    data = await state.get_data()
    multi = bool(data.get("time_multi", True))
    parsed_list = parse_multiple_times_str(message.text or "")
    if not parsed_list:
        example = "<code>09:30</code> или <code>09:00, 18:00</code>" if multi else "<code>09:30</code>"
        await message.answer(
            f"❌ Неверный формат времени. Введите {example}.",
            parse_mode="HTML",
        )
        return

    if not multi:
        await _apply_times_and_confirm(message, db, state, [parsed_list[0]])
        return

    existing: list[str] = data.get("selected_times", [])
    combined = sorted(set(existing) | set(parsed_list))
    await state.update_data(selected_times=combined)
    await _apply_times_and_confirm(message, db, state, combined)


# ---------- Step 5: Confirm, Test, Back & Cancel ----------


@router.callback_query(F.data == "wiz:test")
async def cb_wiz_test(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    chat_id: int = data["chat_id"]
    thread_id: int = data["thread_id"]
    if not await perms.is_group_admin(bot, db, chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора в этой группе", show_alert=True)
        return
    try:
        await bot.send_message(
            chat_id=chat_id,
            message_thread_id=thread_id if thread_id > 0 else None,
            text=data["text"],
            disable_web_page_preview=True,
        )
        await callback.answer("✅ Тестовое сообщение отправлено в тему!", show_alert=True)
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        await callback.answer(f"❌ Не удалось отправить: {exc.message}", show_alert=True)


@router.callback_query(F.data == "wiz:confirm")
async def cb_wiz_confirm(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    chat_id: int = data["chat_id"]
    if not await perms.is_group_admin(bot, db, chat_id, callback.from_user.id):
        await callback.answer("⛔️ Нет прав администратора в этой группе", show_alert=True)
        return

    tz_name = await db.get_user_timezone(callback.from_user.id)
    edit_id: int | None = data.get("edit_reminder_id")

    if edit_id:
        await db.update_reminder_schedule(
            reminder_id=edit_id,
            schedule_type=data["schedule_type"],
            schedule_data=data["schedule_data"],
            tz_name=tz_name,
        )
        await db.set_reminder_active(edit_id, True)
        reminder = await db.get_reminder(edit_id)
        if reminder:
            scheduler.schedule_reminder(reminder)
        await state.clear()
        await callback.answer("✅ Расписание обновлено!")
        if reminder:
            next_dt = scheduler.get_job_next_run(reminder.id) or get_next_run_time(
                reminder.schedule_type, reminder.schedule_data, reminder.timezone
            )
            sched_str = format_schedule_ru(reminder.schedule_type, reminder.schedule_data)
            text = (
                f"✅ <b>Расписание обновлено!</b>\n\n"
                f"🏢 <b>Группа:</b> {esc(reminder.group_title)}\n"
                f"💬 <b>Тема:</b> {esc(reminder.topic_name)}\n"
                f"🔁 <b>Расписание:</b> {esc(sched_str)}\n"
                f"⏭ <b>Ближайшая отправка:</b> {esc(format_next_run_ru(next_dt, reminder.timezone))}\n\n"
                f"📝 <b>Текст:</b>\n<blockquote>{esc(reminder.text)}</blockquote>"
            )
            await edit_or_send(callback, text, reply_markup=reminder_card_kb(reminder))
        return

    reminder = await db.create_reminder(
        chat_id=chat_id,
        thread_id=data["thread_id"],
        created_by=callback.from_user.id,
        text=data["text"],
        schedule_type=data["schedule_type"],
        schedule_data=data["schedule_data"],
        tz_name=tz_name,
    )
    scheduler.schedule_reminder(reminder)
    await state.clear()
    await callback.answer("✅ Напоминание создано!")

    next_dt = scheduler.get_job_next_run(reminder.id) or get_next_run_time(
        reminder.schedule_type, reminder.schedule_data, reminder.timezone
    )
    sched_str = format_schedule_ru(reminder.schedule_type, reminder.schedule_data)
    text = (
        "🎉 <b>Напоминание сохранено и запущено!</b>\n\n"
        f"🏢 <b>Группа:</b> {esc(reminder.group_title)}\n"
        f"💬 <b>Тема:</b> {esc(reminder.topic_name)}\n"
        f"🔁 <b>Расписание:</b> {esc(sched_str)}\n"
        f"⏭ <b>Ближайшая отправка:</b> {esc(format_next_run_ru(next_dt, reminder.timezone))}\n\n"
        f"📝 <b>Текст:</b>\n<blockquote>{esc(reminder.text)}</blockquote>"
    )
    await edit_or_send(callback, text, reply_markup=reminder_card_kb(reminder))


@router.callback_query(F.data.startswith("wiz:back:"))
async def cb_wiz_back(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await callback.answer()
    step = callback.data.split(":")[2]  # type: ignore[union-attr]
    if step == "group":
        await show_step_group(callback, bot, db, perms, state)
    elif step == "topic":
        await show_step_topic(callback, db, state)
    elif step == "text":
        await show_step_text(callback, state)
    elif step == "freq":
        await show_step_schedule_type(callback, state)


@router.callback_query(F.data.in_({"wiz:cancel_edit", "wiz:cancel_any"}))
async def cb_wiz_cancel(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    scheduler: ReminderScheduler,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    edit_id: int | None = data.get("edit_reminder_id")
    await state.clear()
    await callback.answer("Отменено")

    if edit_id:
        reminder = await db.get_reminder(edit_id)
        if reminder:
            from bot.handlers.reminders import render_reminder_card

            await render_reminder_card(callback, reminder, scheduler)
            return

    from bot.handlers.menu import render_main_menu

    await render_main_menu(callback, bot, db, perms, state)
