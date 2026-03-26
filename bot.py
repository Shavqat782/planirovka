import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeDefault
from dotenv import load_dotenv

from handlers import router, set_scheduler, set_bot
from scheduler import setup_scheduler
from database import init_db

load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def set_bot_commands(bot: Bot):
    """Устанавливает меню команд в Telegram."""
    commands = [
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="task", description="Добавить задачу — /task Название 18:00"),
        BotCommand(command="tasks", description="Все задачи на сегодня"),
        BotCommand(command="done", description="Выполнить задачу — /done 3"),
        BotCommand(command="plan", description="AI составит план дня"),
        BotCommand(command="status", description="Статистика: X из Y выполнено"),
        BotCommand(command="mood", description="Поделиться настроением"),
        BotCommand(command="week", description="Отчёт за неделю"),
        BotCommand(command="focus", description="Pomodoro таймер — /focus 25"),
        BotCommand(command="help", description="Все команды и примеры"),
    ]
    await bot.set_my_commands(commands, scope=BotCommandScopeDefault())


async def main():
    # Проверка обязательных переменных
    token = os.getenv("BOT_TOKEN")
    chat_id = os.getenv("MY_CHAT_ID")
    gemini_key = os.getenv("GEMINI_API_KEY")

    if not token:
        logger.error("BOT_TOKEN не задан в .env!")
        return
    if not chat_id:
        logger.error("MY_CHAT_ID не задан в .env!")
        return
    if not gemini_key:
        logger.error("GEMINI_API_KEY не задан в .env!")
        return

    # Инициализация
    bot = Bot(token=token)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    await init_db()
    logger.info("База данных готова")

    scheduler = setup_scheduler(bot, dp.storage)
    scheduler.start()
    logger.info("Планировщик запущен")

    # Передаём scheduler и bot в хэндлеры
    set_scheduler(scheduler)
    set_bot(bot)

    # Устанавливаем меню команд
    await set_bot_commands(bot)
    logger.info("Меню команд установлено")

    logger.info("Бот запускается...")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
