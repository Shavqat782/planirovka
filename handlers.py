import logging
import os
import re
import asyncio
from datetime import datetime, date

from aiogram import Router, F
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    CallbackQuery,
)
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData

import pytz

from aiogram.fsm.context import FSMContext

from database import (
    add_user,
    add_task,
    get_tasks_today,
    mark_done,
    delete_task,
    get_stats_today,
    get_task_by_id,
    get_stats_week,
)
from gemini_coach import GeminiCoach
from scheduler import (
    format_tasks_list,
    schedule_task_reminders,
    cancel_task_jobs,
)
from voice import send_voice_or_text
from voice_input import download_voice, transcribe_audio, detect_intent, parse_time_string
from evening_flow import (
    EveningPlan,
    handle_tasks_input,
    handle_more_tasks,
    handle_question_answer,
)

logger = logging.getLogger(__name__)
router = Router()
coach = GeminiCoach()

# Активные помодоро-сессии
active_pomodoros = {}

# Scheduler и Bot будут переданы из bot.py
_scheduler = None
_bot = None


def set_scheduler(scheduler):
    global _scheduler
    _scheduler = scheduler


def set_bot(bot):
    global _bot
    _bot = bot


# ─── Callback Data ────────────────────────────────────────────


class TaskAction(CallbackData, prefix="task"):
    action: str  # "done" или "delete"
    task_id: int


# ─── HELP TEXT ────────────────────────────────────────────────

HELP_TEXT = """
Команды бота:

ЗАДАЧИ
/task Название 18:00 — добавить задачу
/task Лендинг через 2 часа — умный парсер времени
/tasks — список задач на сегодня (с кнопками)
/done 3 — отметить задачу #3 выполненной
/status — сколько выполнено сегодня

AI КОУЧ
/plan — Gemini составит план дня
/mood Устал немного — поговорить с коучем
/week — отчёт за неделю

ФОКУС
/focus 25 — Pomodoro на 25 минут
/focus 50 — длинная сессия

ГОЛОС
Просто отправь голосовое — бот поймёт:
"добавь задачу купить хлеб в 19"
"напомни позвонить маме через час"
"как мои дела сегодня"

ПОМОЩЬ
/help — это сообщение

Примеры:
/task Сдать отчёт 17:30
/task Купить продукты завтра вечером
"""


# ─── /start ───────────────────────────────────────────────────


@router.message(Command("start"))
async def cmd_start(message: Message):
    """Регистрация и приветствие."""
    await add_user(
        user_id=message.from_user.id,
        username=message.from_user.username,
        name=message.from_user.full_name,
    )
    await message.answer(
        "Привет. Я твой жёсткий планировщик.\n\n"
        "Команды:\n"
        "/task [текст] [HH:MM] — добавить задачу\n"
        "/tasks — список задач (с кнопками)\n"
        "/done [id] — отметить выполненной\n"
        "/plan — план дня от AI\n"
        "/status — статистика дня\n"
        "/mood [текст] — поделиться настроением\n"
        "/week — отчёт за неделю\n"
        "/focus 25 — Pomodoro таймер\n"
        "/help — все команды\n\n"
        "Или просто напиши/скажи голосом — я пойму.\n"
        "Не жди похвалы. Начинай работать."
    )


# ─── /help ────────────────────────────────────────────────────


@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(HELP_TEXT)


# ─── /task (с умным парсером времени) ─────────────────────────


@router.message(Command("task"))
async def cmd_add_task(message: Message):
    """Добавить задачу: /task Закончить лендинг 18:00 или /task Лендинг через 2 часа"""
    content = message.text.replace("/task", "").strip()
    if not content:
        await message.answer("Напиши так: /task Название задачи 18:00")
        return

    # Умный парсер — пробуем разные паттерны времени
    time_patterns = [
        r"\b(\d{1,2}:\d{2})\s*$",
        r"(через\s+\d+\s+(?:час|часа|часов|минут|минуты))\s*$",
        r"(завтра\s+(?:утром|вечером|днём)?)\s*$",
        r"(сегодня\s+(?:утром|вечером|днём)?)\s*$",
    ]

    deadline = None
    task_text = content

    for pattern in time_patterns:
        match = re.search(pattern, content, re.IGNORECASE)
        if match:
            time_str = match.group(1)
            task_text = content[: match.start()].strip()
            deadline = parse_time_string(time_str)
            break

    deadline_str = deadline.strftime("%Y-%m-%d %H:%M") if deadline else None
    task_id = await add_task(message.from_user.id, task_text, deadline_str)

    # Планируем триггеры если есть дедлайн
    if deadline:
        if _scheduler:
            schedule_task_reminders(_scheduler, message.bot, task_id, message.from_user.id, deadline)
        deadline_fmt = deadline.strftime("%H:%M")
        await message.answer(
            f"Задача добавлена: «{task_text}» до {deadline_fmt}\nПоставил напоминания."
        )
    else:
        await message.answer(
            f"Задача добавлена: «{task_text}»\nДедлайн не указан."
        )


# ─── /tasks (с inline кнопками) ──────────────────────────────


@router.message(Command("tasks"))
async def cmd_list_tasks(message: Message):
    """Список задач на сегодня с кнопками."""
    tasks = await get_tasks_today(message.from_user.id)

    if not tasks:
        await message.answer("Задач нет. Добавь: /task Название 18:00")
        return

    for task in tasks:
        status = "✅" if task["done"] else "⏳"
        deadline = f" — {task['deadline']}" if task.get("deadline") else ""
        text = f"{status} {task['text']}{deadline}"

        if not task["done"]:
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="✅ Готово",
                            callback_data=TaskAction(
                                action="done", task_id=task["id"]
                            ).pack(),
                        ),
                        InlineKeyboardButton(
                            text="🗑 Удалить",
                            callback_data=TaskAction(
                                action="delete", task_id=task["id"]
                            ).pack(),
                        ),
                    ]
                ]
            )
            await message.answer(text, reply_markup=keyboard)
        else:
            await message.answer(text)


# ─── Callback для кнопок задач ────────────────────────────────


@router.callback_query(TaskAction.filter())
async def handle_task_action(callback: CallbackQuery, callback_data: TaskAction):
    task = await get_task_by_id(callback_data.task_id)

    if not task:
        await callback.answer("Задача не найдена")
        return

    if callback_data.action == "done":
        await mark_done(callback_data.task_id)

        # Отменяем триггеры
        scheduler = callback.bot.get("scheduler")
        if scheduler:
            cancel_task_jobs(scheduler, callback_data.task_id)

        done, total = await get_stats_today(callback.from_user.id)
        try:
            reaction = await coach.task_done_reaction(task["text"], done, total)
        except Exception:
            reaction = f"Осталось {total - done} задач. Двигайся."

        await callback.message.edit_text(f"✅ {task['text']}")
        await send_voice_or_text(callback.bot, callback.from_user.id, reaction)

    elif callback_data.action == "delete":
        await delete_task(callback_data.task_id)

        # Отменяем триггеры
        scheduler = callback.bot.get("scheduler")
        if scheduler:
            cancel_task_jobs(scheduler, callback_data.task_id)

        await callback.message.edit_text(f"🗑 Удалено: {task['text']}")

    await callback.answer()


# ─── /done ────────────────────────────────────────────────────


@router.message(Command("done"))
async def cmd_done(message: Message):
    """Отметить задачу выполненной: /done 5"""
    parts = message.text.split()
    if len(parts) < 2 or not parts[1].isdigit():
        await message.answer("Укажи ID задачи: /done 5")
        return

    task_id = int(parts[1])
    task = await get_task_by_id(task_id)

    if not task:
        await message.answer("Задача не найдена.")
        return

    if task["done"]:
        await message.answer("Уже отмечена. Не пытайся выполнить одно и то же дважды.")
        return

    success = await mark_done(task_id)
    if not success:
        await message.answer("Не удалось отметить задачу.")
        return

    # Отменяем триггеры
    if _scheduler:
        cancel_task_jobs(_scheduler, task_id)

    # Реакция от Gemini
    done, total = await get_stats_today(message.from_user.id)
    try:
        reaction = await coach.task_done_reaction(task["text"], done, total)
        await send_voice_or_text(message.bot, message.from_user.id, reaction)
    except Exception as e:
        logger.error(f"Gemini task_done error: {e}")
        remaining = total - done
        await message.answer(f"Записал. Осталось {remaining} задач. Двигайся.")


# ─── /plan ────────────────────────────────────────────────────


@router.message(Command("plan"))
async def cmd_plan(message: Message):
    """Gemini составляет план дня."""
    tasks = await get_tasks_today(message.from_user.id)
    try:
        text = await coach.morning_plan(tasks)
        await message.answer(f"ПЛАН ДНЯ\n\n{text}")
    except Exception as e:
        logger.error(f"Gemini plan error: {e}")
        await message.answer("Gemini недоступен. Составляй план сам — ты же взрослый.")


# ─── /status ──────────────────────────────────────────────────


@router.message(Command("status"))
async def cmd_status(message: Message):
    """Статистика дня."""
    done, total = await get_stats_today(message.from_user.id)

    if total == 0:
        await message.answer(
            "У тебя 0 задач на сегодня. Серьёзно? Добавь через /task."
        )
        return

    percent = int((done / total) * 100) if total > 0 else 0
    bar_filled = "█" * (percent // 10)
    bar_empty = "░" * (10 - percent // 10)

    await message.answer(
        f"Статистика дня:\n\n"
        f"Выполнено: {done} из {total}\n"
        f"[{bar_filled}{bar_empty}] {percent}%\n\n"
        f"{'Продолжай.' if done < total else 'Список был маленьким.'}"
    )


# ─── /mood ────────────────────────────────────────────────────


@router.message(Command("mood"))
async def cmd_mood(message: Message):
    """Поделиться настроением: /mood устал"""
    mood_text = message.text.replace("/mood", "").strip()

    if not mood_text:
        await message.answer("Напиши что чувствуешь: /mood устал")
        return

    try:
        response = await coach.mood_response(mood_text)
        await send_voice_or_text(message.bot, message.from_user.id, response)
    except Exception as e:
        logger.error(f"Gemini mood error: {e}")
        await message.answer("Настроение — это роскошь. Открой список задач: /tasks")


# ─── /week ────────────────────────────────────────────────────


@router.message(Command("week"))
async def cmd_week_report(message: Message):
    """Еженедельный отчёт."""
    stats = await get_stats_week(message.from_user.id)

    if not stats:
        await message.answer("Нет данных за эту неделю. Начни добавлять задачи.")
        return

    total = sum(d["total"] for d in stats)
    done = sum(d["done_count"] or 0 for d in stats)

    try:
        report = await coach.weekly_report(stats, done, total)
        await message.answer(f"ОТЧЁТ ЗА НЕДЕЛЮ\n\n{report}")
    except Exception as e:
        logger.error(f"Gemini week error: {e}")
        await message.answer(f"За неделю: {done}/{total} задач. Gemini недоступен.")


# ─── /focus (Pomodoro) ────────────────────────────────────────


@router.message(Command("focus"))
async def cmd_focus(message: Message):
    """Pomodoro таймер: /focus 25"""
    user_id = message.from_user.id

    # Парсим минуты
    parts = message.text.split()
    minutes = 25  # дефолт
    if len(parts) > 1:
        try:
            minutes = int(parts[1])
        except ValueError:
            pass

    if user_id in active_pomodoros:
        await message.answer("Уже идёт сессия фокуса. Заканчивай начатое.")
        return

    await message.answer(
        f"Таймер на {minutes} мин запущен.\nЗакрой всё лишнее. Работай."
    )

    active_pomodoros[user_id] = True

    # Запускаем таймер в фоне
    asyncio.create_task(_run_pomodoro(message.bot, user_id, minutes))


async def _run_pomodoro(bot, user_id: int, minutes: int):
    """Фоновый таймер помодоро."""
    await asyncio.sleep(minutes * 60)
    active_pomodoros.pop(user_id, None)

    try:
        msg = await coach.generate(
            f"Пользователь только что закончил {minutes}-минутную сессию фокусной работы. "
            f"Напиши короткую реакцию — без похвалы, спроси что сделал за это время."
        )
        await send_voice_or_text(bot, user_id, msg)
    except Exception as e:
        logger.error(f"Pomodoro end error: {e}")
        await bot.send_message(user_id, f"Время вышло — {minutes} мин. Что сделал?")


# ─── Голосовые сообщения ──────────────────────────────────────


@router.message(F.voice)
async def handle_voice_message(message: Message):
    """Обработка голосового сообщения — транскрипция + умный интент."""
    user_id = message.from_user.id

    processing_msg = await message.answer("Слушаю...")

    try:
        # Скачиваем и транскрибируем
        audio_path = await download_voice(message.bot, message.voice.file_id)
        text = transcribe_audio(audio_path)
        os.remove(audio_path)

        # Удаляем "Слушаю..."
        try:
            await processing_msg.delete()
        except Exception:
            pass

        # Показываем что расслышали
        await message.answer(f'Услышал: "{text}"')

        # Определяем намерение
        intent_data = await detect_intent(text)
        intent = intent_data.get("intent")

        if intent == "task":
            task_text = intent_data.get("task_text", text)
            time_str = intent_data.get("time")
            deadline = parse_time_string(time_str) if time_str else None
            deadline_str = deadline.strftime("%Y-%m-%d %H:%M") if deadline else None

            task_id = await add_task(user_id, task_text, deadline_str)

            if deadline:
                if _scheduler:
                    schedule_task_reminders(_scheduler, message.bot, task_id, user_id, deadline)
                reply = f"Задача сохранена: «{task_text}» до {deadline.strftime('%H:%M')}. Напомню."
            else:
                reply = f"Задача сохранена: «{task_text}». Дедлайн не указан."

            await send_voice_or_text(message.bot, user_id, reply)

        elif intent == "reminder":
            reminder_text = intent_data.get("reminder_text", text)
            time_str = intent_data.get("time")
            reminder_time = parse_time_string(time_str) if time_str else None

            if reminder_time:
                deadline_str = reminder_time.strftime("%Y-%m-%d %H:%M")
                task_id = await add_task(user_id, reminder_text, deadline_str)
                if _scheduler:
                    schedule_task_reminders(_scheduler, message.bot, task_id, user_id, reminder_time)
                reply = f"Напомню про «{reminder_text}» в {reminder_time.strftime('%H:%M')}."
            else:
                reply = "Не понял время. Скажи точнее — например 'в 19:00' или 'через 2 часа'."

            await send_voice_or_text(message.bot, user_id, reply)

        elif intent == "status":
            done, total = await get_stats_today(user_id)
            tasks = await get_tasks_today(user_id)
            undone = [t for t in tasks if not t["done"]]

            if undone:
                undone_list = ", ".join([t["text"] for t in undone[:3]])
                reply = f"Сегодня {done} из {total}. Ещё не сделано: {undone_list}."
            else:
                reply = f"Все {total} задач выполнены. Это минимум — мог взять больше."

            await send_voice_or_text(message.bot, user_id, reply)

        else:  # chat
            reply = await coach.chat_response(text, user_id)
            await send_voice_or_text(message.bot, user_id, reply)

    except Exception as e:
        logger.error(f"Voice handler error: {e}")
        try:
            await processing_msg.delete()
        except Exception:
            pass
        await message.answer("Не смог обработать голос. Попробуй ещё раз или напиши текстом.")


# ─── Любой текст без команды ──────────────────────────────────


@router.message(F.text)
async def handle_free_text(message: Message, state: FSMContext):
    """Любое сообщение без команды — проверяем FSM состояние, потом Gemini."""
    user_text = message.text

    # Пропускаем если начинается с / (неизвестная команда)
    if user_text.startswith("/"):
        await message.answer("Не знаю такой команды. Напиши /help чтобы увидеть список.")
        return

    # Проверяем FSM — вечернее планирование
    current_state = await state.get_state()

    if current_state == EveningPlan.waiting_tasks:
        await handle_tasks_input(message, state)
        return

    if current_state == EveningPlan.need_more:
        await handle_more_tasks(message, state)
        return

    if current_state == EveningPlan.asking_questions:
        await handle_question_answer(message, state)
        return

    # Обычный свободный текст — Gemini
    try:
        response = await coach.chat_response(user_text, message.from_user.id)
        await send_voice_or_text(message.bot, message.from_user.id, response)
    except Exception as e:
        logger.error(f"Gemini free_chat error: {e}")
        await message.answer("Хватит болтать. Открой задачи: /tasks")
