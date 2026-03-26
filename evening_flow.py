"""
Вечерний поток планирования — 20:00 каждый день.

Поток:
1. 20:00 → бот спрашивает планы на завтра
2. Если нет ответа → напоминает через 10, 5, 10 мин
3. Если задач мало (< 3) → жёстко требует больше
4. Когда задач достаточно → задаёт вопросы про успех
5. После ответов → Gemini планирует завтрашний день с часами
6. Сохраняет задачи + ставит триггеры напоминаний
"""

import os
import re
import json
import logging
import asyncio
from datetime import datetime, date, timedelta

import pytz
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext

from database import add_task
from gemini_coach import GeminiCoach

logger = logging.getLogger(__name__)
coach = GeminiCoach()

# Состояния для вечернего планирования
MIN_TASKS = 3
EVENING_QUESTIONS = [
    "Какую одну вещь ты сделаешь завтра, чтобы стать лучше чем сегодня?",
    "Что конкретно мешало тебе сегодня сделать больше?",
    "Назови одного человека который добился того чего ты хочешь. Что он делает а ты нет?",
]


class EveningPlan(StatesGroup):
    waiting_tasks = State()      # Ждём список задач
    need_more = State()          # Мало задач — требуем больше
    asking_questions = State()   # Задаём вопросы
    planning = State()           # Gemini планирует


# Хранилище данных пользователя внутри этого потока
# user_id → {"tasks": [...], "answers": [...], "question_idx": int, "nag_count": int}
_evening_data = {}


def get_data(user_id: int) -> dict:
    if user_id not in _evening_data:
        _evening_data[user_id] = {
            "tasks": [],
            "answers": [],
            "question_idx": 0,
            "nag_count": 0,
        }
    return _evening_data[user_id]


def clear_data(user_id: int):
    _evening_data.pop(user_id, None)


# ─── Вечерний запрос (вызывается из scheduler) ───────────────


async def evening_ask_job(bot, chat_id: int, dp_storage):
    """20:00 — спрашиваем планы на завтра."""
    try:
        text = (
            "Слушай, уже 20:00. Время планировать завтра.\n\n"
            "Напиши свои задачи на завтра. Каждую задачу с новой строки.\n"
            "Если знаешь время — пиши так: задача HH:MM\n\n"
            "Пример:\n"
            "Лендинг 10:00\n"
            "Спортзал 18:00\n"
            "Прочитать книгу\n\n"
            "Давай, не тяни."
        )
        await bot.send_message(chat_id, text)

        # Устанавливаем FSM состояние через storage
        from aiogram.fsm.storage.base import StorageKey
        key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=chat_id)
        await dp_storage.set_state(key, EveningPlan.waiting_tasks)

        data = get_data(chat_id)
        data["nag_count"] = 0

        # Планируем напоминалки если не ответит
        _schedule_nag_reminders(bot, chat_id)

    except Exception as e:
        logger.error(f"evening_ask_job error: {e}")


def _schedule_nag_reminders(bot, chat_id: int):
    """Планирует напоминание через 10, 15, 25 мин если нет ответа."""
    from scheduler import _get_scheduler
    scheduler = _get_scheduler()
    if not scheduler:
        return

    tz_name = os.getenv("TIMEZONE", "Asia/Dushanbe")
    tz = pytz.timezone(tz_name)
    now = datetime.now(tz)

    nag_messages = [
        "Эй, я тебя спросил. Какие планы на завтра? Или ты собрался опять без плана жить?",
        "Серьёзно? 15 минут прошло. Напиши хотя бы 3 задачи. Или ты реально такой слабак что даже спланировать не можешь?",
        "Последний раз спрашиваю. Если не напишешь — значит завтра опять пустой день. Твои родители не для этого пахали.",
    ]

    for i, (minutes, msg) in enumerate([(10, nag_messages[0]), (15, nag_messages[1]), (25, nag_messages[2])]):
        run_at = now + timedelta(minutes=minutes)
        scheduler.add_job(
            _nag_job,
            trigger="date",
            run_date=run_at,
            args=[bot, chat_id, msg],
            id=f"evening_nag_{i}",
            replace_existing=True,
        )


async def _nag_job(bot, chat_id: int, message: str):
    """Напоминание если пользователь не ответил."""
    data = get_data(chat_id)
    if not data["tasks"]:  # Ещё не написал задач
        await bot.send_message(chat_id, message)


def cancel_nag_jobs():
    """Отменяет напоминалки когда пользователь ответил."""
    from scheduler import _get_scheduler
    scheduler = _get_scheduler()
    if not scheduler:
        return
    for i in range(3):
        try:
            scheduler.remove_job(f"evening_nag_{i}")
        except Exception:
            pass


# ─── Обработка ответов пользователя ──────────────────────────


async def handle_tasks_input(message, state: FSMContext) -> bool:
    """Обработка когда пользователь пишет задачи. Возвращает True если обработано."""
    user_id = message.from_user.id
    data = get_data(user_id)

    # Отменяем напоминалки
    cancel_nag_jobs()

    # Парсим задачи из сообщения (каждая строка = задача)
    lines = [line.strip() for line in message.text.strip().split("\n") if line.strip()]
    for line in lines:
        # Убираем нумерацию типа "1.", "2)", "- "
        clean = re.sub(r"^[\d]+[.)]\s*", "", line)
        clean = re.sub(r"^[-•]\s*", "", clean)
        if clean:
            data["tasks"].append(clean)

    total_tasks = len(data["tasks"])

    if total_tasks < MIN_TASKS:
        # Мало задач — требуем больше
        harsh = await coach.generate(
            f"Пользователь написал только {total_tasks} задач на завтра: {', '.join(data['tasks'])}.\n"
            f"Это слишком мало. Нужно минимум {MIN_TASKS}.\n"
            "Скажи ему что он слабак, используй мат. Потребуй больше задач.\n"
            "Стиль: агрессивный, с матом, но мотивирующий. 2-3 предложения."
        )
        await message.answer(harsh + "\n\nДавай ещё задачи. Пиши:")
        await state.set_state(EveningPlan.need_more)
        return True

    # Достаточно задач — переходим к вопросам
    await _start_questions(message, state)
    return True


async def handle_more_tasks(message, state: FSMContext) -> bool:
    """Пользователь дописывает задачи."""
    user_id = message.from_user.id
    data = get_data(user_id)

    lines = [line.strip() for line in message.text.strip().split("\n") if line.strip()]
    for line in lines:
        clean = re.sub(r"^[\d]+[.)]\s*", "", line)
        clean = re.sub(r"^[-•]\s*", "", clean)
        if clean:
            data["tasks"].append(clean)

    total_tasks = len(data["tasks"])

    if total_tasks < MIN_TASKS:
        harsh = await coach.generate(
            f"Пользователь добавил задач, итого {total_tasks}. Всё ещё мало.\n"
            f"Задачи: {', '.join(data['tasks'])}\n"
            "Скажи ему жёстко с матом что этого мало. 2 предложения."
        )
        await message.answer(harsh + "\n\nЕщё давай:")
        return True

    await _start_questions(message, state)
    return True


async def _start_questions(message, state: FSMContext):
    """Начинаем задавать вопросы про успех."""
    user_id = message.from_user.id
    data = get_data(user_id)
    data["question_idx"] = 0
    data["answers"] = []

    total = len(data["tasks"])
    tasks_list = "\n".join([f"  {i+1}. {t}" for i, t in enumerate(data["tasks"])])

    await message.answer(
        f"Записал {total} задач:\n{tasks_list}\n\n"
        "Теперь ответь на пару вопросов. Коротко и честно."
    )

    # Первый вопрос
    await message.answer(EVENING_QUESTIONS[0])
    await state.set_state(EveningPlan.asking_questions)


async def handle_question_answer(message, state: FSMContext) -> bool:
    """Обработка ответов на вопросы."""
    user_id = message.from_user.id
    data = get_data(user_id)

    # Сохраняем ответ
    data["answers"].append(message.text.strip())
    data["question_idx"] += 1

    if data["question_idx"] < len(EVENING_QUESTIONS):
        # Задаём следующий вопрос
        q = EVENING_QUESTIONS[data["question_idx"]]
        # Gemini коротко реагирует на ответ перед следующим вопросом
        reaction = await coach.generate(
            f'Пользователь ответил: "{message.text.strip()}"\n'
            "Коротко отреагируй (1 предложение, жёстко, без похвалы) и задай следующий вопрос:\n"
            f"Вопрос: {q}"
        )
        await message.answer(reaction)
        return True

    # Все вопросы отвечены — Gemini планирует день
    await state.set_state(EveningPlan.planning)
    await _generate_plan(message, state)
    return True


async def _generate_plan(message, state: FSMContext):
    """Gemini создаёт план на завтра с часами."""
    user_id = message.from_user.id
    data = get_data(user_id)

    tasks_str = "\n".join([f"- {t}" for t in data["tasks"]])
    answers_str = "\n".join([
        f"Вопрос: {EVENING_QUESTIONS[i]}\nОтвет: {a}"
        for i, a in enumerate(data["answers"])
    ])

    prompt = (
        f"Задачи пользователя на завтра:\n{tasks_str}\n\n"
        f"Ответы на вопросы:\n{answers_str}\n\n"
        "Составь жёсткий план на завтра. ПРАВИЛА:\n"
        "1. Каждой задаче назначь конкретное время (HH:MM)\n"
        "2. Распредели с утра до вечера разумно\n"
        "3. Начни с фразы типа 'Вот, чмошник, твой план на завтра:'\n"
        "4. Используй мат и грубость, но конструктивно\n"
        "5. В конце добавь угрозу — что будет если не выполнит\n"
        "6. Упомяни родителей которые пахают\n"
        "7. Формат СТРОГО:\n"
        "ПЛАН:\n"
        "HH:MM — задача\n"
        "HH:MM — задача\n"
        "...\n\n"
        "ВАЖНО: ответь ТОЛЬКО планом в формате выше + жёсткий текст.\n"
        "Ответь СТРОГО JSON (без markdown):\n"
        '{"message": "твой жёсткий текст с планом", "tasks": [{"text": "задача", "time": "HH:MM"}, ...]}'
    )

    try:
        raw = await coach.generate(prompt)
        # Парсим JSON
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
            if raw.endswith("```"):
                raw = raw[:-3]
            raw = raw.strip()
        if raw.startswith("json"):
            raw = raw[4:].strip()

        result = json.loads(raw)
        plan_message = result.get("message", raw)
        planned_tasks = result.get("tasks", [])

        await message.answer(plan_message)

        # Сохраняем задачи и планируем триггеры
        tz_name = os.getenv("TIMEZONE", "Asia/Dushanbe")
        tz = pytz.timezone(tz_name)
        tomorrow = date.today() + timedelta(days=1)
        saved_count = 0

        from scheduler import schedule_task_reminders, _get_scheduler

        for t in planned_tasks:
            task_text = t.get("text", "")
            time_str = t.get("time", "")
            if not task_text:
                continue

            deadline = None
            deadline_str = None
            if time_str:
                try:
                    hour, minute = map(int, time_str.split(":"))
                    deadline = tz.localize(
                        datetime(tomorrow.year, tomorrow.month, tomorrow.day, hour, minute)
                    )
                    deadline_str = deadline.strftime("%Y-%m-%d %H:%M")
                except Exception:
                    pass

            task_id = await add_task(user_id, task_text, deadline_str)
            saved_count += 1

            if deadline:
                scheduler = _get_scheduler()
                if scheduler:
                    from handlers import _bot
                    schedule_task_reminders(scheduler, _bot or message.bot, task_id, user_id, deadline)

        await message.answer(
            f"Записал {saved_count} задач на завтра. Напоминания поставлены.\n"
            "Иди спать. Завтра будет тяжёлый день."
        )

    except json.JSONDecodeError:
        # Если JSON не спарсился — отправляем как текст и сохраняем без времени
        await message.answer(raw if raw else "Не смог спланировать. Добавь задачи вручную: /task")
        for task_text in data["tasks"]:
            await add_task(user_id, task_text)

    except Exception as e:
        logger.error(f"Evening plan generation error: {e}")
        await message.answer("Ошибка при планировании. Добавь задачи вручную: /task")

    # Очищаем данные и состояние
    clear_data(user_id)
    await state.clear()
