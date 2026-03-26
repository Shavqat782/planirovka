# Brutal Coach Bot — Жёсткий AI-Планировщик

Telegram бот-планировщик с жёстким AI-коучем на базе Gemini. Никаких похвал — только правда и действия.

## Возможности

- **Управление задачами** — добавляй задачи с дедлайнами
- **Автоматические напоминания** — за 30 мин, в дедлайн, через 30 мин после
- **Жёсткий AI-коуч** — Gemini как строгий друг, который не хвалит
- **Утренний план** — каждый день в 08:00
- **Ночной разбор** — каждый день в 23:00
- **Мотивационные удары** — 3 раза в день без предупреждения

## Команды

| Команда | Описание |
|---------|----------|
| `/start` | Регистрация и меню |
| `/task [текст] [HH:MM]` | Добавить задачу (время опционально) |
| `/tasks` | Список задач на сегодня |
| `/done [id]` | Отметить задачу выполненной |
| `/plan` | AI составляет план дня |
| `/status` | Статистика (X из Y выполнено) |
| `/mood [текст]` | Поделиться настроением |

## Требования

- Python 3.11+

## Установка

### 1. Получи токены

- **BOT_TOKEN**: создай бота через [@BotFather](https://t.me/BotFather)
- **GEMINI_API_KEY**: получи на [aistudio.google.com](https://aistudio.google.com)
- **MY_CHAT_ID**: узнай через [@userinfobot](https://t.me/userinfobot)

### 2. Установи зависимости

```bash
pip install -r requirements.txt
```

### 3. Настрой .env

Скопируй `.env.example` в `.env` и заполни:

```bash
cp .env.example .env
```

```env
BOT_TOKEN=123456:ABC-DEF...
GEMINI_API_KEY=AIza...
MY_CHAT_ID=123456789
USER_NAME=Шавкат
TIMEZONE=Asia/Dushanbe
```

### 4. Запусти

```bash
python bot.py
```

## Для Termux (Android)

```bash
pkg install python
pip install -r requirements.txt
cp .env.example .env
nano .env  # заполни токены
python bot.py
```

## Структура

```
планировшик/
├── bot.py           ← точка входа
├── handlers.py      ← команды бота
├── database.py      ← SQLite CRUD
├── scheduler.py     ← APScheduler + джобы
├── gemini_coach.py  ← Gemini API
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```
