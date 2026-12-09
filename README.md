# Swimming Bot

Telegram-бот для учёта, расписания и финансов учеников тренера по плаванию.

## Установка

### Требования
- Python 3.11+
- Telegram Bot Token от @BotFather

### Быстрый старт (Windows)

1. Скопируйте `.env.example` в `.env`
2. Вставьте ваш токен бота в `.env`:
   ```
   BOT_TOKEN=ваш_токен_от_BotFather
   ```
3. Запустите `run.bat`

### Вручную

```bash
# Установка зависимостей
pip install -r requirements.txt

# Инициализация БД
python scripts/init_db.py

# Запуск бота
python main.py
```

## Настройка BotFather

1. Найдите @BotFather в Telegram
2. Отправьте `/newbot`
3. Введите имя и username
4. Скопируйте токен и вставьте в `.env`

## Функциональность

### MVP (реализовано)
- ✅ Регистрация тренера/ученика/помощника
- ✅ Подтверждение тренером
- ✅ Тарифы (создание, редактирование, отключение)
- ✅ Расписание на день/неделю
- ✅ Отметка посещаемости
- ✅ Финансы: должники, оплачено, отметка оплаты
- ✅ Dashboard с базовой статистикой
- ✅ Расписание ученика
- ✅ История посещений ученика
- ✅ Статус оплаты ученика

### Второй этап
- 🔧 Напоминания об оплате (APScheduler)
- 🔧 Напоминания о неотмеченных посещениях
- 🔧 Утренний дайджест
- 🔧 Отмена/перенос занятий с уведомлениями
- 🔧 Расширенный dashboard

## Структура проекта

```
bot_swimming/
├── config/
│   └── settings.py
├── db_models/
│   ├── models.py
│   └── database.py
├── handlers/
│   ├── states.py
│   ├── keyboards.py
│   ├── filters.py
│   ├── start.py
│   ├── tariffs.py
│   ├── schedule.py
│   ├── finance.py
│   └── dashboard.py
├── scripts/
│   └── init_db.py
├── main.py
├── requirements.txt
├── .env.example
└── run.bat
```

## Запуск

### Windows
```
cd E:\HermesT\Alu\bot_swimming
pip install -r requirements.txt
copy .env.example .env
# отредактируйте .env
python main.py
```

## Ограничения

- Long polling (не webhook)
- SQLite (для продакшена использовать PostgreSQL)
- Напоминания реализованы частично (APScheduler интегрирован, но jobs не реализованы)
- Тесты не добавлены (smoke-тест через запуск)

## Источники

- aiogram 3.34.0: https://docs.aiogram.dev/
- SQLAlchemy 2.1.10: https://docs.sqlalchemy.org/en/20/
- APScheduler 3.x: https://apscheduler.readthedocs.io/en/3.x/