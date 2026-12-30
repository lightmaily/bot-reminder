from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.database import Database
from bot.handlers import edit_or_send, esc
from bot.keyboards import (
    back_home_kb,
    group_topics_manage_kb,
    groups_manage_kb,
    main_menu_kb,
    settings_tz_kb,
)
from bot.permissions import PermissionService
from bot.schedule_utils import format_tz_short, parse_timezone_input, parse_topic_link
from bot.states import SettingsStates, TopicManageStates

router = Router(name="menu")
router.message.filter(F.chat.type == ChatType.PRIVATE)
router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)


async def render_main_menu(
    target: CallbackQuery | Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await state.clear()
    user_id = target.from_user.id  # type: ignore[union-attr]
    groups = await perms.get_admin_groups(bot, db, user_id)
    chat_ids = [g.chat_id for g in groups]
    active_reminders = await db.list_reminders_for_chats(chat_ids, active_only=True)
    tz_name = await db.get_user_timezone(user_id)

    text = (
        "🏠 <b>Главное меню — Бот-напоминатель</b>\n\n"
        f"🏢 Доступных групп (вы админ): <b>{len(groups)}</b>\n"
        f"⏰ Активных напоминаний: <b>{len(active_reminders)}</b>\n"
        f"🕒 Часовой пояс: <b>{esc(format_tz_short(tz_name))}</b>\n\n"
    )
    if not groups:
        text += (
            "<i>Пока нет подключённых групп. Нажмите «❓ Как подключить группу» ниже — "
            "это займёт 30 секунд.</i>"
        )
    else:
        text += "Выберите действие:"

    await edit_or_send(target, text, reply_markup=main_menu_kb(len(active_reminders), len(groups)))


@router.message(CommandStart())
@router.message(Command("menu"))
async def cmd_start(
    message: Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await render_main_menu(message, bot, db, perms, state)


@router.callback_query(F.data == "menu:home")
async def cb_home(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await callback.answer()
    await render_main_menu(callback, bot, db, perms, state)


@router.callback_query(F.data == "menu:help_connect")
async def cb_help_connect(callback: CallbackQuery, bot: Bot) -> None:
    await callback.answer()
    me = await bot.get_me()
    username = f"@{me.username}" if me.username else "этого бота"
    text = (
        "❓ <b>Как подключить группу с темами</b>\n\n"
        f"1️⃣ Добавьте {esc(username)} в вашу Telegram-группу.\n"
        "2️⃣ Назначьте бота <b>администратором</b> (нужно право отправки сообщений, чтобы он мог писать в темы и автоматически видеть названия тем).\n"
        "3️⃣ Как добавить темы в список:\n"
        "   • Любое новое сообщение в теме или создание темы бот запомнит сам.\n"
        "   • Чтобы сразу добавить старую тему — напишите внутри неё команду:\n"
        "     <code>/topic Название темы</code>\n"
        "   • Или просто скопируйте ссылку на тему и вставьте её здесь через кнопку <b>«🔗 Добавить тему по ссылке»</b>.\n\n"
        "🔐 <i>Управлять напоминаниями в ЛС могут только администраторы подключённой группы.</i>"
    )
    await edit_or_send(callback, text, reply_markup=back_home_kb())


# ---------- Settings (Timezone) ----------


@router.callback_query(F.data == "menu:settings")
async def cb_settings(callback: CallbackQuery, db: Database, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    tz_name = await db.get_user_timezone(callback.from_user.id)
    text = (
        "⚙️ <b>Настройки · Часовой пояс</b>\n\n"
        f"Текущий: <b>{esc(format_tz_short(tz_name))}</b>\n\n"
        "Выберите ваш часовой пояс из списка или введите вручную:"
    )
    await edit_or_send(callback, text, reply_markup=settings_tz_kb(tz_name))


@router.callback_query(F.data.startswith("tz:set:"))
async def cb_set_tz(callback: CallbackQuery, db: Database) -> None:
    tz_name = callback.data.split(":", 2)[2]  # type: ignore[union-attr]
    await db.set_user_timezone(callback.from_user.id, tz_name)
    await callback.answer(f"Часовой пояс сохранён: {tz_name}")
    text = (
        "⚙️ <b>Настройки · Часовой пояс</b>\n\n"
        f"Текущий: <b>{esc(format_tz_short(tz_name))}</b>\n\n"
        "✅ Часовой пояс обновлён. Новые напоминания будут создаваться по этому времени."
    )
    await edit_or_send(callback, text, reply_markup=settings_tz_kb(tz_name))


@router.callback_query(F.data == "tz:custom")
async def cb_custom_tz(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(SettingsStates.entering_timezone)
    text = (
        "✏️ <b>Ввод часового пояса</b>\n\n"
        "Отправьте смещение от UTC или название региона, например:\n"
        "• <code>UTC+5</code> или <code>+5</code>\n"
        "• <code>Europe/Moscow</code>\n"
        "• <code>Asia/Almaty</code>"
    )
    await edit_or_send(callback, text, reply_markup=back_home_kb())


@router.message(SettingsStates.entering_timezone)
async def msg_custom_tz(message: Message, db: Database, state: FSMContext) -> None:
    parsed = parse_timezone_input(message.text or "")
    if not parsed:
        await message.answer(
            "❌ Не удалось распознать часовой пояс. Попробуйте, например, <code>UTC+5</code> или <code>Europe/Moscow</code>.",
            parse_mode="HTML",
            reply_markup=back_home_kb(),
        )
        return
    await db.set_user_timezone(message.from_user.id, parsed)  # type: ignore[union-attr]
    await state.clear()
    await message.answer(
        f"✅ Часовой пояс установлен: <b>{esc(format_tz_short(parsed))}</b>",
        parse_mode="HTML",
        reply_markup=settings_tz_kb(parsed),
    )


# ---------- Groups & Topics Management ----------


@router.callback_query(F.data == "menu:groups")
async def cb_groups(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    perms.invalidate(user_id=callback.from_user.id)
    groups = await perms.get_admin_groups(bot, db, callback.from_user.id)
    if not groups:
        text = (
            "🏢 <b>Мои группы и темы</b>\n\n"
            "Пока не найдено ни одной подключённой группы, где вы являетесь администратором.\n\n"
            "Добавьте бота в группу (лучше с правами админа) и нажмите «🔄 Обновить список»."
        )
    else:
        text = (
            "🏢 <b>Мои группы и темы</b>\n\n"
            "Выберите группу, чтобы посмотреть или переименовать её темы:"
        )
    await edit_or_send(callback, text, reply_markup=groups_manage_kb(groups))


async def _show_group_topics(
    target: CallbackQuery | Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    chat_id: int,
) -> None:
    user_id = target.from_user.id  # type: ignore[union-attr]
    if not await perms.is_group_admin(bot, db, chat_id, user_id):
        await edit_or_send(target, "⛔️ У вас нет прав администратора в этой группе.", reply_markup=back_home_kb())
        return
    group = await db.get_group(chat_id)
    if not group:
        await edit_or_send(target, "❌ Группа не найдена.", reply_markup=back_home_kb())
        return
    topics = await db.list_topics(chat_id)
    kind = "Форум-группа (с темами)" if group.is_forum else "Обычная группа"
    lines = [
        f"🏢 <b>{esc(group.title)}</b>",
        f"Тип: <i>{kind}</i>",
        "",
        f"💬 <b>Известные темы ({len(topics)}):</b>",
    ]
    for t in topics:
        tid_hint = "General" if t.thread_id == 0 else f"ID {t.thread_id}"
        lines.append(f"• {esc(t.name)} <i>({tid_hint})</i>")
    lines.append("")
    lines.append("Нажмите на тему, чтобы переименовать её, или добавьте новую тему по ссылке / командой <code>/topic Название</code> в самой теме.")
    await edit_or_send(target, "\n".join(lines), reply_markup=group_topics_manage_kb(group, topics))


@router.callback_query(F.data.startswith("grp:view:"))
async def cb_group_view(
    callback: CallbackQuery,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    chat_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    await _show_group_topics(callback, bot, db, perms, chat_id)


@router.callback_query(F.data.startswith("grp:add_topic_link:"))
async def cb_group_add_topic_link(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    chat_id = int(callback.data.split(":")[2])  # type: ignore[union-attr]
    await state.set_state(TopicManageStates.entering_topic_link)
    await state.update_data(manage_chat_id=chat_id)
    text = (
        "🔗 <b>Добавление темы по ссылке</b>\n\n"
        "Откройте нужную тему в группе, скопируйте ссылку на тему или на любое сообщение внутри неё "
        "(вида <code>https://t.me/c/1234567890/42</code>) и отправьте сюда.\n\n"
        "<i>Можно сразу дописать название через пробел, например:</i>\n"
        "<code>https://t.me/c/1234567890/42 Отчёты</code>"
    )
    await edit_or_send(callback, text, reply_markup=back_home_kb())


@router.message(TopicManageStates.entering_topic_link)
async def msg_group_add_topic_link(
    message: Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    expected_chat_id: int = data["manage_chat_id"]
    raw = (message.text or "").strip()
    parsed = parse_topic_link(raw)
    if not parsed:
        await message.answer(
            "❌ Не вижу ссылку формата <code>https://t.me/c/...</code>. Попробуйте ещё раз.",
            parse_mode="HTML",
            reply_markup=back_home_kb(),
        )
        return

    link_chat_id, thread_id = parsed
    if link_chat_id != expected_chat_id:
        await message.answer(
            "⚠️ Эта ссылка ведёт в другую группу. Скопируйте ссылку из выбранной группы.",
            reply_markup=back_home_kb(),
        )
        return

    # Optional name after the URL
    parts = raw.split(maxsplit=1)
    custom_name = parts[1].strip() if len(parts) > 1 else ""
    topic_name = custom_name or ("General (Основная)" if thread_id == 0 else f"Тема #{thread_id}")
    await db.upsert_topic(expected_chat_id, thread_id, topic_name, overwrite_name=bool(custom_name))
    await state.clear()
    await message.answer(f"✅ Тема <b>{esc(topic_name)}</b> сохранена!", parse_mode="HTML")
    await _show_group_topics(message, bot, db, perms, expected_chat_id)


@router.callback_query(F.data.startswith("grp:rename_topic:"))
async def cb_rename_topic(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    _, _, chat_id_s, thread_id_s = callback.data.split(":")  # type: ignore[union-attr]
    await state.set_state(TopicManageStates.entering_topic_name)
    await state.update_data(manage_chat_id=int(chat_id_s), manage_thread_id=int(thread_id_s))
    text = (
        "✏️ <b>Переименование темы</b>\n\n"
        "Отправьте новое понятное название для этой темы (оно отображается только в меню бота):"
    )
    await edit_or_send(callback, text, reply_markup=back_home_kb())


@router.message(TopicManageStates.entering_topic_name)
async def msg_rename_topic(
    message: Message,
    bot: Bot,
    db: Database,
    perms: PermissionService,
    state: FSMContext,
) -> None:
    new_name = (message.text or "").strip()
    if not new_name or len(new_name) > 80:
        await message.answer("❌ Название должно быть от 1 до 80 символов. Попробуйте ещё раз.")
        return
    data = await state.get_data()
    chat_id: int = data["manage_chat_id"]
    thread_id: int = data["manage_thread_id"]
    if not await perms.is_group_admin(bot, db, chat_id, message.from_user.id):  # type: ignore[union-attr]
        await state.clear()
        await message.answer("⛔️ У вас нет прав администратора в этой группе.", reply_markup=back_home_kb())
        return
    await db.upsert_topic(chat_id, thread_id, new_name, overwrite_name=True)
    await state.clear()
    await message.answer(f"✅ Название обновлено: <b>{esc(new_name)}</b>", parse_mode="HTML")
    await _show_group_topics(message, bot, db, perms, chat_id)
