import os
import re
import logging
from datetime import datetime, date, timedelta

import pytz
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from database import get_tasks_today, get_task_by_id, get_stats_today
from gemini_coach import GeminiCoach
from voice import send_voice_or_text

logger = logging.getLogger(__name__)
coach = GeminiCoach()

# Глобальная ссылка на scheduler для evening_flow
_scheduler_ref = None


def _get_scheduler():
    return _scheduler_ref


# ─── Джобы ────────────────────────────────────────────────────


async def morning_plan_job(bot, chat_id: int):
    """Утренний план — 08:00."""
    try:
        tasks = await get_tasks_today(chat_id)
        text = await coach.morning_plan(tasks)
        msg = f"УТРО\n\n{text}"
        await send_voice_or_text(bot, chat_id, msg, use_voice=False)
    except Exception as e:
        logger.error(f"morning_plan_job error: {e}")


async def night_report_job(bot, chat_id: int):
    """Ночной разбор дня — 23:00."""
    try:
        done, total = await get_stats_today(chat_id)
        tasks = await get_tasks_today(chat_id)
        done_tasks = [t["text"] for t in tasks if t["done"]]
        undone_tasks = [t["text"] for t in tasks if not t["done"]]
        text = await coach.night_report(done, total, done_tasks, undone_tasks)
        msg = f"ИТОГ ДНЯ\n\n{text}"
        await send_voice_or_text(bot, chat_id, msg, use_voice=False)
    except Exception as e:
        logger.error(f"night_report_job error: {e}")


async def random_motivation_job(bot, chat_id: int):
    """Рандомная мотивация — 11:00, 15:00, 19:00."""
    try:
        tasks = await get_tasks_today(chat_id)
        done, total = await get_stats_today(chat_id)
        text = await coach.random_motivation(tasks, done, total)
        await send_voice_or_text(bot, chat_id, text, use_voice=False)
    except Exception as e:
        logger.error(f"random_motivation_job error: {e}")


async def pre_deadline_job(bot, user_id: int, task_id: int):
    """За 30 минут до дедлайна."""
    try:
        task = await get_task_by_id(task_id)
        if task and not task["done"]:
            text = await coach.pre_deadline(task["text"], task["deadline"])
            msg = f"30 МИН ДО ДЕДЛАЙНА\n\n{text}"
            await send_voice_or_text(bot, user_id, msg, use_voice=False)
    except Exception as e:
        logger.error(f"pre_deadline_job error: {e}")


async def deadline_job(bot, user_id: int, task_id: int):
    """Ровно в дедлайн."""
    try:
        task = await get_task_by_id(task_id)
        if task and not task["done"]:
            msg = f"ВРЕМЯ ВЫШЛО.\n\n{task['text']}\n\nГотово? Напиши /done {task_id}"
            await send_voice_or_text(bot, user_id, msg, use_voice=False)
    except Exception as e:
        logger.error(f"deadline_job error: {e}")


async def post_deadline_check_job(bot, user_id: int, task_id: int):
    """Через 30 минут после дедлайна — жёсткий чекер."""
    try:
        task = await get_task_by_id(task_id)
        if task and not task["done"]:
            text = await coach.overdue_check(task["text"], task["deadline"])
            await send_voice_or_text(bot, user_id, text, use_voice=False)
    except Exception as e:
        logger.error(f"post_deadline_check_job error: {e}")


# ─── Setup ────────────────────────────────────────────────────


def setup_scheduler(bot, dp_storage=None) -> AsyncIOScheduler:
    """Инициализация планировщика — фиксированные ежедневные джобы."""
    global _scheduler_ref

    tz_name = os.getenv("TIMEZONE", "Asia/Dushanbe")
    tz = pytz.timezone(tz_name)
    scheduler = AsyncIOScheduler(timezone=tz)
    _scheduler_ref = scheduler

    chat_id = int(os.getenv("MY_CHAT_ID"))

    # Утренний план — 08:00
    scheduler.add_job(
        morning_plan_job,
        CronTrigger(hour=8, minute=0, timezone=tz),
        args=[bot, chat_id],
        id="morning_plan",
        replace_existing=True,
    )

    # Вечернее планирование — 20:00
    from evening_flow import evening_ask_job
    scheduler.add_job(
        evening_ask_job,
        CronTrigger(hour=20, minute=0, timezone=tz),
        args=[bot, chat_id, dp_storage],
        id="evening_plan",
        replace_existing=True,
    )

    # Ночной отчёт — 23:00
    scheduler.add_job(
        night_report_job,
        CronTrigger(hour=23, minute=0, timezone=tz),
        args=[bot, chat_id],
        id="night_report",
        replace_existing=True,
    )

    # Рандомные мотивации — 11:00, 15:00, 19:00
    for hour in [11, 15, 19]:
        scheduler.add_job(
            random_motivation_job,
            CronTrigger(hour=hour, minute=0, timezone=tz),
            args=[bot, chat_id],
            id=f"motivation_{hour}",
            replace_existing=True,
        )

    logger.info("Планировщик настроен: утро, вечер 20:00, ночь, 3x мотивация")
    return scheduler


# ─── Триггеры задач ───────────────────────────────────────────


def schedule_task_reminders(
    scheduler: AsyncIOScheduler,
    bot,
    task_id: int,
    user_id: int,
    deadline: datetime,
):
    """Планирует 3 триггера при создании задачи с дедлайном."""
    tz_name = os.getenv("TIMEZONE", "Asia/Dushanbe")
    tz = pytz.timezone(tz_name)
    now = datetime.now(tz)

    # Если deadline naive — локализуем
    if deadline.tzinfo is None:
        deadline = tz.localize(deadline)

    # За 30 минут до дедлайна
    pre_time = deadline - timedelta(minutes=30)
    if pre_time > now:
        scheduler.add_job(
            pre_deadline_job,
            DateTrigger(run_date=pre_time, timezone=tz),
            args=[bot, user_id, task_id],
            id=f"pre_{task_id}",
            replace_existing=True,
        )

    # Ровно в дедлайн
    if deadline > now:
        scheduler.add_job(
            deadline_job,
            DateTrigger(run_date=deadline, timezone=tz),
            args=[bot, user_id, task_id],
            id=f"deadline_{task_id}",
            replace_existing=True,
        )

    # Через 30 минут после дедлайна — чекер
    post_time = deadline + timedelta(minutes=30)
    if post_time > now:
        scheduler.add_job(
            post_deadline_check_job,
            DateTrigger(run_date=post_time, timezone=tz),
            args=[bot, user_id, task_id],
            id=f"post_{task_id}",
            replace_existing=True,
        )

    logger.info(f"Триггеры задачи #{task_id} запланированы (дедлайн: {deadline})")


def cancel_task_jobs(scheduler: AsyncIOScheduler, task_id: int):
    """Удаляет оставшиеся джобы задачи при /done."""
    for prefix in ["pre", "deadline", "post"]:
        job_id = f"{prefix}_{task_id}"
        try:
            scheduler.remove_job(job_id)
        except Exception:
            pass  # Джоб уже сработал — нормально


# ─── Парсинг времени ──────────────────────────────────────────


def parse_task_command(text: str):
    """
    Парсит '/task Текст задачи 18:00'.
    Возвращает (task_text, deadline_datetime | None).
    """
    content = text.replace("/task", "").strip()
    time_pattern = r"\b(\d{1,2}:\d{2})\s*$"
    match = re.search(time_pattern, content)

    if match:
        time_str = match.group(1)
        task_text = content[: match.start()].strip()
        today = date.today()
        hour, minute = map(int, time_str.split(":"))

        tz_name = os.getenv("TIMEZONE", "Asia/Dushanbe")
        tz = pytz.timezone(tz_name)
        deadline = tz.localize(
            datetime(today.year, today.month, today.day, hour, minute)
        )
        return task_text, deadline
    else:
        return content, None


def format_tasks_list(tasks: list) -> str:
    """Форматирование списка задач для вывода."""
    if not tasks:
        return "Задач нет. Добавь: /task Название 18:00"

    lines = []
    for t in tasks:
        status = "✓" if t["done"] else "○"
        deadline = f" — {t['deadline']}" if t.get("deadline") else ""
        lines.append(f"{status} [{t['id']}] {t['text']}{deadline}")

    return "\n".join(lines)
