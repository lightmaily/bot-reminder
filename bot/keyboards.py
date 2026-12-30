from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database import GroupRecord, ReminderRecord, TopicRecord
from bot.schedule_utils import POPULAR_TIMEZONES, WEEKDAYS_RU, format_schedule_ru

TIME_PRESETS = ["08:00", "09:00", "10:00", "12:00", "15:00", "18:00", "20:00", "21:00"]


def truncate(text: str, max_len: int = 34) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= max_len else clean[: max_len - 1] + "…"


# ---------- Main Menu & Settings ----------


def main_menu_kb(active_count: int, groups_count: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Создать напоминание", callback_data="wiz:start")
    kb.button(text=f"📋 Мои напоминания ({active_count})", callback_data="rem:list")
    kb.button(text=f"🏢 Группы и темы ({groups_count})", callback_data="menu:groups")
    kb.button(text="⚙️ Часовой пояс", callback_data="menu:settings")
    kb.button(text="❓ Как подключить группу", callback_data="menu:help_connect")
    kb.adjust(1, 1, 1, 2)
    return kb.as_markup()


def back_home_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    return kb.as_markup()


def settings_tz_kb(current_tz: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for tz_name, label in POPULAR_TIMEZONES:
        mark = "✅ " if tz_name == current_tz else ""
        kb.button(text=f"{mark}{label}", callback_data=f"tz:set:{tz_name}")
    kb.button(text="✏️ Ввести свой (например UTC+5)", callback_data="tz:custom")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


# ---------- Groups & Topics Management ----------


def groups_manage_kb(groups: list[GroupRecord]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for g in groups:
        icon = "🗂" if g.is_forum else "💬"
        kb.button(text=f"{icon} {truncate(g.title, 32)}", callback_data=f"grp:view:{g.chat_id}")
    kb.button(text="➕ Как подключить новую группу", callback_data="menu:help_connect")
    kb.button(text="🔄 Обновить список", callback_data="menu:groups")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def group_topics_manage_kb(group: GroupRecord, topics: list[TopicRecord]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in topics:
        kb.button(
            text=f"✏️ {truncate(t.name, 28)}",
            callback_data=f"grp:rename_topic:{group.chat_id}:{t.thread_id}",
        )
    kb.button(text="➕ Создать напоминание в этой группе", callback_data=f"wiz:grp_direct:{group.chat_id}")
    if group.is_forum:
        kb.button(text="🔗 Добавить тему по ссылке", callback_data=f"grp:add_topic_link:{group.chat_id}")
    kb.button(text="🔄 Обновить темы", callback_data=f"grp:view:{group.chat_id}")
    kb.button(text="◀️ К списку групп", callback_data="menu:groups")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


# ---------- Creation Wizard ----------


def wizard_groups_kb(groups: list[GroupRecord]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for g in groups:
        icon = "🗂" if g.is_forum else "💬"
        kb.button(text=f"{icon} {truncate(g.title, 34)}", callback_data=f"wiz:grp:{g.chat_id}")
    kb.button(text="➕ Как подключить группу?", callback_data="menu:help_connect")
    kb.button(text="❌ Отмена", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def wizard_topics_kb(topics: list[TopicRecord]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for t in topics:
        kb.button(text=f"💬 {truncate(t.name, 34)}", callback_data=f"wiz:topic:{t.thread_id}")
    kb.button(text="🔗 Добавить тему по ссылке", callback_data="wiz:topic_link")
    kb.button(text="🔄 Обновить темы", callback_data="wiz:topic_refresh")
    kb.button(text="◀️ Назад (к группам)", callback_data="wiz:back:group")
    kb.button(text="❌ Отмена", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def wizard_text_kb(is_forum: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    back_target = "topic" if is_forum else "group"
    kb.button(text="◀️ Назад", callback_data=f"wiz:back:{back_target}")
    kb.button(text="❌ Отмена", callback_data="menu:home")
    kb.adjust(2)
    return kb.as_markup()


def wizard_schedule_type_kb(is_editing: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📅 Каждый день", callback_data="wiz:freq:daily")
    kb.button(text="🗓 По дням недели", callback_data="wiz:freq:weekly")
    kb.button(text="📆 Раз в месяц", callback_data="wiz:freq:monthly")
    kb.button(text="⏱ Каждые N часов / дней", callback_data="wiz:freq:interval")
    kb.button(text="1️⃣ Один раз (дата и время)", callback_data="wiz:freq:once")
    if is_editing:
        kb.button(text="❌ Отмена", callback_data="wiz:cancel_edit")
    else:
        kb.button(text="◀️ Назад (к тексту)", callback_data="wiz:back:text")
        kb.button(text="❌ Отмена", callback_data="menu:home")
    kb.adjust(1, 1, 1, 1, 1, 2)
    return kb.as_markup()


def wizard_time_presets_kb(
    back_cb: str = "wiz:back:freq",
    selected_times: list[str] | None = None,
    multi: bool = True,
) -> InlineKeyboardMarkup:
    selected = set(selected_times or [])
    kb = InlineKeyboardBuilder()
    for t in TIME_PRESETS:
        mark = "✅" if (multi and t in selected) else "🕒"
        kb.button(text=f"{mark} {t}", callback_data=f"wiz:time:{t.replace(':', '')}")
    kb.adjust(4, 4)

    if multi:
        kb.row(
            InlineKeyboardButton(text="⚡ 2 раза (09:00, 18:00)", callback_data="wiz:tpreset:2"),
            InlineKeyboardButton(text="⚡ 3 раза (09, 14, 19)", callback_data="wiz:tpreset:3"),
        )
        if selected:
            kb.row(
                InlineKeyboardButton(text=f"➡️ Готово ({len(selected)} раз/день)", callback_data="wiz:times_done"),
                InlineKeyboardButton(text="🧹 Сброс", callback_data="wiz:tpreset:clear"),
            )

    kb.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data=back_cb),
        InlineKeyboardButton(text="❌ Отмена", callback_data="wiz:cancel_any"),
    )
    return kb.as_markup()


def wizard_once_date_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📍 Сегодня", callback_data="wiz:once_day:today")
    kb.button(text="➡️ Завтра", callback_data="wiz:once_day:tomorrow")
    kb.button(text="◀️ Назад", callback_data="wiz:back:freq")
    kb.button(text="❌ Отмена", callback_data="wiz:cancel_any")
    kb.adjust(2, 2)
    return kb.as_markup()


def wizard_weekdays_kb(selected_days: set[int], every_weeks: int = 1) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for idx, label in enumerate(WEEKDAYS_RU):
        mark = "✅" if idx in selected_days else "⬜"
        kb.button(text=f"{mark} {label}", callback_data=f"wiz:wday:{idx}")
    kb.adjust(4, 3)

    kb.row(
        InlineKeyboardButton(text="💼 Будни", callback_data="wiz:wpreset:weekdays"),
        InlineKeyboardButton(text="🌴 Выходные", callback_data="wiz:wpreset:weekend"),
        InlineKeyboardButton(text="🔄 Все", callback_data="wiz:wpreset:all"),
    )
    week_labels = [(1, "Кажд. нед."), (2, "Раз в 2 нед."), (3, "Раз в 3 нед."), (4, "Раз в 4 нед.")]
    kb.row(
        *[
            InlineKeyboardButton(
                text=f"{'✅' if every_weeks == w else '⬜'} {lbl}",
                callback_data=f"wiz:wfreq:{w}",
            )
            for w, lbl in week_labels[:2]
        ]
    )
    kb.row(
        *[
            InlineKeyboardButton(
                text=f"{'✅' if every_weeks == w else '⬜'} {lbl}",
                callback_data=f"wiz:wfreq:{w}",
            )
            for w, lbl in week_labels[2:]
        ]
    )
    if selected_days:
        kb.row(InlineKeyboardButton(text="➡️ Выбрать время", callback_data="wiz:wdays_done"))
    kb.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="wiz:back:freq"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="wiz:cancel_any"),
    )
    return kb.as_markup()


def wizard_monthly_day_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for day in ["1", "5", "10", "15", "20", "25"]:
        kb.button(text=f"{day}-е число", callback_data=f"wiz:mday:{day}")
    kb.adjust(3, 3)
    kb.row(InlineKeyboardButton(text="🔚 Последний день месяца", callback_data="wiz:mday:last"))
    kb.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="wiz:back:freq"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="wiz:cancel_any"),
    )
    return kb.as_markup()


def wizard_interval_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    presets = [
        ("Каждые 30 мин", "minutes:30"),
        ("Каждый 1 ч", "hours:1"),
        ("Каждые 2 ч", "hours:2"),
        ("Каждые 4 ч", "hours:4"),
        ("Каждые 6 ч", "hours:6"),
        ("Каждые 12 ч", "hours:12"),
        ("Каждые 2 дня", "days:2"),
        ("Каждые 3 дня", "days:3"),
    ]
    for label, payload in presets:
        kb.button(text=f"⏱ {label}", callback_data=f"wiz:intv:{payload}")
    kb.adjust(2)
    kb.row(
        InlineKeyboardButton(text="◀️ Назад", callback_data="wiz:back:freq"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="wiz:cancel_any"),
    )
    return kb.as_markup()


def wizard_confirm_kb(is_editing: bool = False) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if is_editing:
        kb.button(text="✅ Сохранить расписание", callback_data="wiz:confirm")
        kb.button(text="🔁 Изменить расписание", callback_data="wiz:back:freq")
        kb.button(text="❌ Отмена", callback_data="wiz:cancel_edit")
        kb.adjust(1, 1, 1)
    else:
        kb.button(text="✅ Сохранить напоминание", callback_data="wiz:confirm")
        kb.button(text="🧪 Тест в тему (не сохраняя)", callback_data="wiz:test")
        kb.button(text="🔁 Изменить расписание", callback_data="wiz:back:freq")
        kb.button(text="✏️ Изменить текст", callback_data="wiz:back:text")
        kb.button(text="❌ Отмена", callback_data="menu:home")
        kb.adjust(1, 1, 2, 1)
    return kb.as_markup()


# ---------- Reminders List & Card ----------


def reminders_groups_filter_kb(
    groups: list[GroupRecord],
    counts_by_chat: dict[int, tuple[int, int]],  # chat_id -> (active, total)
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    total_all = sum(t for _, t in counts_by_chat.values())
    kb.button(text=f"📋 Все напоминания ({total_all})", callback_data="rem:all")
    for g in groups:
        active, total = counts_by_chat.get(g.chat_id, (0, 0))
        icon = "🗂" if g.is_forum else "💬"
        kb.button(
            text=f"{icon} {truncate(g.title, 26)} ({active}/{total})",
            callback_data=f"rem:grp:{g.chat_id}",
        )
    kb.button(text="➕ Создать напоминание", callback_data="wiz:start")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def reminders_list_kb(
    reminders: list[ReminderRecord],
    back_cb: str,
    chat_id_for_create: int | None = None,
) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for r in reminders:
        status = "🟢" if r.is_active else "⏸"
        sched = format_schedule_ru(r.schedule_type, r.schedule_data)
        label = f"{status} {truncate(r.topic_name, 14)} · {truncate(r.text, 20)}"
        kb.button(text=label, callback_data=f"rem:card:{r.id}")
    if chat_id_for_create is not None:
        kb.button(text="➕ Новое в этой группе", callback_data=f"wiz:grp_direct:{chat_id_for_create}")
    else:
        kb.button(text="➕ Создать напоминание", callback_data="wiz:start")
    kb.button(text="◀️ Назад", callback_data=back_cb)
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def reminder_card_kb(reminder: ReminderRecord) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    toggle_text = "⏸ Поставить на паузу" if reminder.is_active else "▶️ Включить"
    reads_toggle = "👁 Кнопка «Прочитал»: Вкл" if reminder.track_reads else "👁 Кнопка «Прочитал»: Выкл"
    kb.button(text=toggle_text, callback_data=f"rem:toggle:{reminder.id}")
    kb.button(text="🚀 Отправить сейчас", callback_data=f"rem:send_now:{reminder.id}")
    kb.button(text="👁 Кто прочитал", callback_data=f"rem:reads:{reminder.id}")
    kb.button(text=reads_toggle, callback_data=f"rem:toggle_reads:{reminder.id}")
    kb.button(text="✏️ Изменить текст", callback_data=f"rem:edit_text:{reminder.id}")
    kb.button(text="🔁 Изменить расписание", callback_data=f"rem:edit_sched:{reminder.id}")
    kb.button(text="🗑 Удалить", callback_data=f"rem:del_ask:{reminder.id}")
    kb.button(text="◀️ К списку группы", callback_data=f"rem:grp:{reminder.chat_id}")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(2, 2, 2, 1, 2)
    return kb.as_markup()


def reminder_reads_kb(reminder_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Обновить", callback_data=f"rem:reads:{reminder_id}")
    kb.button(text="◀️ К карточке", callback_data=f"rem:card:{reminder_id}")
    kb.button(text="🏠 Главное меню", callback_data="menu:home")
    kb.adjust(2, 1)
    return kb.as_markup()


def reminder_delete_confirm_kb(reminder_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Да, удалить", callback_data=f"rem:del_yes:{reminder_id}")
    kb.button(text="❌ Нет, оставить", callback_data=f"rem:card:{reminder_id}")
    kb.adjust(2)
    return kb.as_markup()
