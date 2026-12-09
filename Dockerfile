# Этап 1: Сборка зависимостей
FROM python:3.11-slim AS builder

WORKDIR /app

# Копируем только файл зависимостей для кэширования слоёв
COPY requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt

# Этап 2: Финальный образ
FROM python:3.11-slim

WORKDIR /app

# Копируем установленные зависимости из этапа сборки
COPY --from=builder /root/.local /root/.local
ENV PATH=/root/.local/bin:$PATH

# Копируем код бота
COPY . .

# Команда запуска: бот + health-сервер (Render free tier)
CMD ["python", "run_web.py"]