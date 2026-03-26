import edge_tts
import os
import logging
import tempfile
import aiofiles
from aiogram.types import BufferedInputFile

logger = logging.getLogger(__name__)

VOICE = "ru-RU-DmitryNeural"  # строгий мужской голос


async def text_to_voice(text: str, filename: str = "reply.mp3") -> str:
    """Конвертирует текст в голосовое сообщение. Возвращает путь к файлу."""
    path = os.path.join(tempfile.gettempdir(), filename)
    try:
        communicate = edge_tts.Communicate(text, VOICE)
        await communicate.save(path)
        return path
    except Exception as e:
        raise RuntimeError(f"edge-tts ошибка: {e}")


async def send_voice_message(bot, chat_id: int, text: str):
    """Отправляет голосовое сообщение в Telegram."""
    path = await text_to_voice(text)
    try:
        async with aiofiles.open(path, "rb") as audio:
            content = await audio.read()
        voice_file = BufferedInputFile(content, filename="voice.mp3")
        await bot.send_voice(chat_id, voice_file)
    finally:
        if os.path.exists(path):
            os.remove(path)


async def send_voice_or_text(bot, chat_id: int, text: str, use_voice: bool = False):
    """Отправляет голосом если use_voice=True, иначе текстом."""
    if use_voice:
        try:
            await send_voice_message(bot, chat_id, text)
            await bot.send_message(chat_id, text)
        except Exception as e:
            logger.warning(f"Голос не сработал, отправляю текстом: {e}")
            await bot.send_message(chat_id, text)
    else:
        await bot.send_message(chat_id, text)
