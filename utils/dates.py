"""Locale-independent Russian date/weekday/month formatting.

Never use ``strftime('%A')`` / ``'%B'`` for user-facing text: the output
depends on the OS locale (English on a default Windows/Linux install), which
is exactly how weekday names leaked out in English. These helpers are explicit
and deterministic.
"""
from datetime import date

WEEKDAYS_FULL = [
    "Понедельник", "Вторник", "Среда", "Четверг",
    "Пятница", "Суббота", "Воскресенье",
]
WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Genitive (for "7 декабря 2026"), index 1..12.
MONTHS_GEN = [
    "", "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]
# Nominative (for a month title "Декабрь 2026"), index 1..12.
MONTHS_NOM = [
    "", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]


def ru_weekday(d: date, short: bool = False) -> str:
    return (WEEKDAYS_SHORT if short else WEEKDAYS_FULL)[d.weekday()]


def ru_date(d: date) -> str:
    """7 декабря 2026"""
    return f"{d.day} {MONTHS_GEN[d.month]} {d.year}"


def ru_month(d: date) -> str:
    """Декабрь 2026"""
    return f"{MONTHS_NOM[d.month]} {d.year}"


def fmt_dmy_wd(d: date, short: bool = True) -> str:
    """07.12.2026 (Пн)"""
    return f"{d.strftime('%d.%m.%Y')} ({ru_weekday(d, short)})"


def fmt_dm_wd(d: date, short: bool = True) -> str:
    """07.12 (Пн)"""
    return f"{d.strftime('%d.%m')} ({ru_weekday(d, short)})"


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    """Russian pluralization: plural_ru(1,'платёж','платежа','платежей')."""
    n = abs(n) % 100
    if 11 <= n <= 14:
        return many
    d = n % 10
    if d == 1:
        return one
    if 2 <= d <= 4:
        return few
    return many
