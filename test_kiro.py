"""Быстрый тест API ключа Kiro AI (Claude Sonnet 4.5)"""
import asyncio
from openai import AsyncOpenAI
from dotenv import load_dotenv
import os

load_dotenv(os.path.join(os.path.dirname(__file__) or ".", ".env"))

async def test():
    key = os.getenv("KIRO_API_KEY")
    if not key:
        print("KIRO_API_KEY не найден в .env!")
        return

    print(f"Ключ найден: {key[:10]}...{key[-6:]}")
    print("Отправляю тестовый запрос к kr/claude-sonnet-4.5...")

    client = AsyncOpenAI(
        api_key=key,
        base_url="http://localhost:20128/v1",
    )

    try:
        response = await client.chat.completions.create(
            model="kr/claude-sonnet-4.5",
            messages=[
                {"role": "user", "content": "Скажи 'привет' одним словом"}
            ],
            max_tokens=50,
        )
        reply = response.choices[0].message.content
        print(f"Ответ от Claude: {reply}")
        print("API ключ Kiro AI работает!")
    except Exception as e:
        print(f"Ошибка: {e}")

asyncio.run(test())
