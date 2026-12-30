from aiogram.fsm.state import State, StatesGroup


class ReminderWizard(StatesGroup):
    choosing_group = State()
    choosing_topic = State()
    entering_topic_link = State()
    entering_text = State()
    choosing_schedule_type = State()
    entering_once_datetime = State()
    entering_once_time_for_date = State()
    choosing_weekdays = State()
    entering_monthly_day = State()
    entering_time = State()
    entering_interval = State()
    confirming = State()


class ReminderEdit(StatesGroup):
    entering_new_text = State()


class SettingsStates(StatesGroup):
    entering_timezone = State()


class TopicManageStates(StatesGroup):
    entering_topic_link = State()
    entering_topic_name = State()
