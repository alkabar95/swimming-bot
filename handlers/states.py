"""FSM States for registration and various dialogs."""
from aiogram.fsm.state import State, StatesGroup


class RegistrationStates(StatesGroup):
    """States for user registration flow."""
    choosing_role = State()
    # Student registration
    student_name = State()
    student_phone = State()
    student_birth_date = State()
    student_type = State()
    student_trainer = State()
    # Assistant registration
    assistant_name = State()
    assistant_phone = State()
    assistant_trainer = State()


class TariffStates(StatesGroup):
    """States for tariff creation/editing."""
    name = State()
    type = State()
    price = State()
    period_days = State()
    reminder_days = State()
    weekdays = State()
    time_slots = State()
    confirm = State()


class PaymentStates(StatesGroup):
    """States for payment marking."""
    select_student = State()
    confirm_amount = State()
    confirm_period = State()
    confirm = State()


class ScheduleStates(StatesGroup):
    """States for schedule management."""
    select_date = State()
    view_lesson = State()
    cancel_lesson = State()
    reschedule_lesson = State()


class UserManagementStates(StatesGroup):
    """States for user management."""
    select_user = State()
    confirm_action = State()
    # Manual add (student roster)
    add_name = State()
    add_phone = State()
    add_type = State()
    # Edit existing account (field-specific input steps)
    edit_name = State()
    edit_phone = State()
    edit_birth = State()
    edit_paid_until = State()


class NotificationSettingsStates(StatesGroup):
    """States for notification settings."""
    attendance_reminder_hours = State()
    daily_digest_hour = State()