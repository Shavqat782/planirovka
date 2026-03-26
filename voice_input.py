import os
import json
import logging
import tempfile
from datetime import datetime

import pytz
import dateparser
import google.generativeai as genai
from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)

# Загружаем модель один раз при старте
_whisper_model = None


def get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        logger.info("Загрузка Whisper модели (small)...")
        _whisper_model = WhisperModel("small", device="cpu", compute_type="int8")
        logger.info("Whisper модель загружена")
    return _whisper_model


async def download_voice(bot, file_id: str) -> str:
    """Скачивает голосовое сообщение из Telegram."""
    file = await bot.get_file(file_id)
    path = os.path.join(tempfile.gettempdir(), f"voice_{file_id}.ogg")
    await bot.download_file(file.file_path, path)
    return path


def transcribe_audio(audio_path: str) -> str:
    """Транскрибирует аудио в текст через faster-whisper."""
    model = get_whisper_model()
    segments, _ = model.transcribe(audio_path, language="ru")
    return " ".join([seg.text for seg in segments]).strip()


async def detect_intent(text: str) -> dict:
    """
    Gemini определяет намерение из текста.
    Возвращает JSON: {"intent": "...", ...}
    """
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    model = genai.GenerativeModel("gemini-flash-latest")

    tz = pytz.timezone(os.getenv("TIMEZONE", "Asia/Dushanbe"))
    now = datetime.now(tz)

    prompt = f"""Проанализируй текст и определи намерение. Текущее время: {now.strftime('%H:%M %d.%m.%Y')}.

Текст: "{text}"

Ответь ТОЛЬКО JSON без markdown, один из вариантов:

Если это задача с дедлайном:
{{"intent": "task", "task_text": "краткое название задачи", "time": "HH:MM или null"}}

Если это напоминание без конкретной задачи:
{{"intent": "reminder", "reminder_text": "о чём напомнить", "time": "HH:MM или через X минут/часов"}}

Если это обычный разговор или вопрос:
{{"intent": "chat", "message": "оригинальный текст"}}

Если это вопрос о задачах/статусе:
{{"intent": "status"}}

Примеры:
"напомни купить хлеб в 7 вечера" → {{"intent": "reminder", "reminder_text": "купить хлеб", "time": "19:00"}}
"надо закончить лендинг до 18" → {{"intent": "task", "task_text": "закончить лендинг", "time": "18:00"}}
"как дела" → {{"intent": "chat", "message": "как дела"}}
"что у меня на сегодня" → {{"intent": "status"}}
"""

    try:
        response = model.generate_content(prompt)
        raw = response.text.strip()
        raw = raw.replace("```json", "").replace("```", "").strip()
        return json.loads(raw)
    except Exception as e:
        logger.error(f"detect_intent error: {e}")
        return {"intent": "chat", "message": text}


def parse_time_string(time_str: str) -> datetime | None:
    """Парсит время из строки: '18:00', 'через 2 часа', 'завтра утром'."""
    if not time_str or time_str == "null":
        return None

    tz = pytz.timezone(os.getenv("TIMEZONE", "Asia/Dushanbe"))

    # Сначала пробуем простой формат HH:MM
    try:
        t = datetime.strptime(time_str, "%H:%M")
        now = datetime.now(tz)
        result = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        if result < now:
            from datetime import timedelta
            result = result + timedelta(days=1)
        return result
    except ValueError:
        pass

    # Потом dateparser для "через 2 часа", "завтра" и т.д.
    parsed = dateparser.parse(
        time_str,
        settings={
            "TIMEZONE": str(tz),
            "PREFER_DATES_FROM": "future",
            "RETURN_AS_TIMEZONE_AWARE": True,
        },
    )
    return parsed
