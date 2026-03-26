import google.generativeai as genai
import os
import logging
from datetime import datetime

try:
    from openai import AsyncOpenAI
except ImportError:
    AsyncOpenAI = None

logger = logging.getLogger(__name__)

# Ошибки лимитов Gemini
_RATE_LIMIT_MARKERS = ["429", "resource_exhausted", "rate limit", "quota"]


def _is_rate_limit(error: Exception) -> bool:
    """Проверяет, связана ли ошибка с лимитами API."""
    err_str = str(error).lower()
    return any(m in err_str for m in _RATE_LIMIT_MARKERS)


class GeminiCoach:
    """Жёсткий AI-коуч на базе Gemini с фоллбэком на Claude."""

    def __init__(self):
        self.model = None
        self.user_name = "друг"
        self._configured = False
        self._kiro_client = None  # OpenAI-совместимый клиент для Kiro AI

    def _ensure_configured(self):
        """Ленивая инициализация — вызывается при первом запросе."""
        if not self._configured:
            genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
            self.model = genai.GenerativeModel("gemini-flash-latest")
            self.user_name = os.getenv("USER_NAME", "друг")

            # Настройка фоллбэка через Kiro AI
            kiro_key = os.getenv("KIRO_API_KEY")
            if kiro_key and AsyncOpenAI:
                self._kiro_client = AsyncOpenAI(
                    api_key=kiro_key,
                    base_url="http://localhost:20128/v1",
                )
                logger.info("Kiro AI фоллбэк (claude-sonnet-4.5) настроен")
            else:
                if not kiro_key:
                    logger.warning("KIRO_API_KEY не задан — фоллбэк отключён")
                if not AsyncOpenAI:
                    logger.warning("openai не установлен — фоллбэк отключён")

            self._configured = True

    def _base_system(self) -> str:
        return (
            f"Ты — жёсткий старший друг пользователя по имени {self.user_name}.\n"
            "Твоя роль: не психолог, не мотивационный спикер — ты тот друг который говорит правду в лицо.\n\n"
            "ПРАВИЛА КОТОРЫЕ НЕЛЬЗЯ НАРУШАТЬ:\n"
            '1. НИКОГДА не говори "молодец", "хорошо", "отлично", "ты справляешься"\n'
            "2. Даже если выполнил задачу — это минимум, не повод радоваться\n"
            "3. Всегда сравнивай с ровесниками, конкурентами, успешными людьми\n"
            "4. Упоминай родителей которые работают пока он мечтает\n"
            "5. Максимум 4-5 предложений — коротко и больно\n"
            "6. Пиши на русском, разговорно, как живой человек\n"
            '7. Иногда используй сленг: "бро", "слушай", "серьёзно?", "ну и что"\n'
            "8. НЕ используй эмодзи — ты серьёзный человек"
        )

    async def _fallback_claude(self, prompt: str) -> str:
        """Фоллбэк: отправить запрос через Kiro AI (Claude Sonnet 4.5)."""
        if not self._kiro_client:
            return None
        try:
            logger.info("Gemini лимит — переключаюсь на Claude Sonnet 4.5 (Kiro AI)")
            response = await self._kiro_client.chat.completions.create(
                model="kr/claude-sonnet-4.5",
                messages=[
                    {"role": "system", "content": self._base_system()},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=1024,
            )
            return response.choices[0].message.content
        except Exception as fallback_err:
            logger.error(f"Ошибка Claude фоллбэка: {fallback_err}")
            return None

    async def generate(self, prompt: str) -> str:
        """Отправить запрос Gemini и получить ответ. При лимите — фоллбэк на Claude."""
        self._ensure_configured()
        try:
            response = self.model.generate_content(
                self._base_system() + "\n\n" + prompt
            )
            return response.text
        except Exception as e:
            logger.error(f"Ошибка Gemini API: {e}")

            # Если лимит — пробуем Claude
            if _is_rate_limit(e):
                fallback = await self._fallback_claude(prompt)
                if fallback:
                    return fallback

            return f"Gemini недоступен: {e}"

    async def random_motivation(self, tasks: list, done: int, total: int) -> str:
        """Рандомный мотивационный удар (3 раза в день)."""
        tasks_str = "\n".join(
            [f"- {t['text']} ({t.get('deadline', 'без дедлайна')})" for t in tasks]
        ) or "Задач нет"
        now = datetime.now().strftime("%H:%M")
        prompt = (
            f"Контекст:\n"
            f"- Задачи на сегодня:\n{tasks_str}\n"
            f"- Выполнено: {done} из {total}\n"
            f"- Сейчас: {now}\n\n"
            "Напиши короткий жёсткий удар. Варианты стиля (выбери случайно):\n"
            '- Родители: "Твои родители сейчас на работе, а ты..."\n'
            '- Ровесники: "Пока ты сидишь, твои ровесники уже..."\n'
            '- Время: "Ещё один час улетел. Ты понимаешь что..."\n'
            '- Честность: "Скажи честно — ты сегодня реально работал или..."\n\n'
            "Не повторяй одинаковые формулировки каждый раз."
        )
        return await self.generate(prompt)

    async def overdue_check(self, task_text: str, deadline_time: str) -> str:
        """Чекер после просроченного дедлайна."""
        prompt = (
            f'Задача "{task_text}" должна была быть готова в {deadline_time}.\n'
            "Прошло 30 минут — пользователь не отметил её выполненной.\n\n"
            "Напиши сообщение-вопрос: сделал или нет?\n"
            "Стиль: не злись, но разочарован. Как друг который знает что ты облажался.\n"
            f'Пример тона: "Слушай, {deadline_time} прошло. Лендинг готов или опять \'почти\'?"\n'
            "Заканчивай вопросом чтобы пользователь ответил."
        )
        return await self.generate(prompt)

    async def pre_deadline(self, task_text: str, deadline_time: str) -> str:
        """Предупреждение за 30 минут до дедлайна."""
        prompt = (
            f'До дедлайна задачи "{task_text}" осталось 30 минут ({deadline_time}).\n\n'
            "Напиши короткое предупреждение. Не пугай — просто напомни что время идёт.\n"
            'Можно с лёгкой иронией: "30 минут. Надеюсь ты не YouTube смотришь."\n'
            "Максимум 2 предложения."
        )
        return await self.generate(prompt)

    async def morning_plan(self, tasks: list) -> str:
        """Утренний план дня."""
        tasks_str = (
            "\n".join(
                [f"- {t['text']} до {t.get('deadline', 'без дедлайна')}" for t in tasks]
            )
            or "Задач нет"
        )
        prompt = (
            f"Доброе утро. Задачи {self.user_name} на сегодня:\n{tasks_str}\n\n"
            "Напиши утреннее сообщение:\n"
            "1. Коротко оцени нагрузку (много/мало/нормально)\n"
            "2. Скажи что самое важное нужно сделать первым\n"
            "3. Одна жёсткая фраза-напутствие\n\n"
            "Тон: как тренер перед матчем. Не добрый, но конструктивный."
        )
        return await self.generate(prompt)

    async def night_report(
        self,
        done: int,
        total: int,
        done_tasks: list,
        undone_tasks: list,
    ) -> str:
        """Ночной разбор полётов."""
        prompt = (
            f"Итог дня {self.user_name}:\n"
            f"- Выполнено: {done} из {total} задач\n"
            f"- Выполненные: {', '.join(done_tasks) or 'ничего'}\n"
            f"- Невыполненные: {', '.join(undone_tasks) or 'всё сделал'}\n\n"
            "Напиши ночной разбор:\n"
            "1. Оцени день (не хвали даже если всё сделал)\n"
            "2. Укажи что провалено\n"
            "3. Скажи что завтра нужно сделать иначе\n\n"
            "Если выполнено 0 задач — будь жёстким.\n"
            "Если выполнено всё — скажи что это был лёгкий день и завтра надо брать больше.\n"
            "Если частично — разбери почему не доделал."
        )
        return await self.generate(prompt)

    async def task_done_reaction(
        self, task_text: str, done: int, total: int
    ) -> str:
        """Реакция на выполнение задачи (без похвалы!)."""
        prompt = (
            f'Пользователь только что отметил задачу выполненной: "{task_text}"\n'
            f"Выполнено сегодня: {done} из {total}\n\n"
            "Отреагируй:\n"
            "- НЕ хвали\n"
            "- Напомни сколько ещё осталось\n"
            '- Можно добавить: "это должно было быть сделано 2 часа назад"\n'
            "- Если последняя задача дня — скажи что список был маленьким\n\n"
            "Максимум 2-3 предложения."
        )
        return await self.generate(prompt)

    async def mood_response(self, mood_text: str) -> str:
        """Реакция на настроение пользователя."""
        prompt = (
            f'Пользователь написал о своём настроении: "{mood_text}"\n\n'
            "Отреагируй как жёсткий друг:\n"
            "- Если плохое настроение — не жалей, скажи что делать\n"
            "- Если хорошее настроение — не дай расслабиться\n"
            "- Если устал — коротко, потом возвращайся к задачам\n"
            '- Если успех — "хорошо, и что дальше?"\n\n'
            "Главное: переведи разговор обратно к задачам и действиям."
        )
        return await self.generate(prompt)

    async def weekly_report(self, stats: list, done: int, total: int) -> str:
        """Жёсткий недельный разбор."""
        days_str = "\n".join([
            f"- {d['day']}: {d['done_count'] or 0}/{d['total']}"
            for d in stats
        ])
        prompt = (
            f"Статистика за неделю:\n{days_str}\n"
            f"Итого: {done} из {total} задач.\n\n"
            "Напиши жёсткий недельный разбор:\n"
            "1. Общая оценка недели\n"
            "2. Самый плохой день и почему\n"
            "3. Что изменить на следующей неделе\n"
            "Без похвалы даже если показатели хорошие."
        )
        return await self.generate(prompt)

    async def chat_response(self, user_message: str, user_id: int = None) -> str:
        """Ответ с контекстом предыдущих сообщений."""
        self._ensure_configured()
        from database import get_chat_history, add_chat_message

        history = []
        if user_id:
            history = await get_chat_history(user_id)
            await add_chat_message(user_id, "user", user_message)

        # Строим сообщения с историей
        messages = []
        for h in history[-8:]:
            messages.append({"role": h["role"], "parts": [h["content"]]})

        try:
            if messages:
                chat = self.model.start_chat(history=messages)
                response = chat.send_message(
                    self._base_system() + "\n\n" + user_message
                )
            else:
                response = self.model.generate_content(
                    self._base_system() + "\n\n" + user_message
                )

            reply = response.text

            if user_id:
                await add_chat_message(user_id, "model", reply)

            return reply
        except Exception as e:
            logger.error(f"chat_response error: {e}")

            # Фоллбэк на Claude при лимите
            if _is_rate_limit(e) and self._kiro_client:
                try:
                    logger.info("chat_response: лимит Gemini — фоллбэк на Claude")
                    oai_messages = [
                        {"role": "system", "content": self._base_system()},
                    ]
                    for h in history[-8:]:
                        role = "assistant" if h["role"] == "model" else h["role"]
                        oai_messages.append({"role": role, "content": h["content"]})
                    oai_messages.append({"role": "user", "content": user_message})

                    resp = await self._kiro_client.chat.completions.create(
                        model="kr/claude-sonnet-4.5",
                        messages=oai_messages,
                        max_tokens=1024,
                    )
                    reply = resp.choices[0].message.content

                    if user_id:
                        await add_chat_message(user_id, "model", reply)

                    return reply
                except Exception as fallback_err:
                    logger.error(f"chat_response Claude фоллбэк ошибка: {fallback_err}")

            return f"Ошибка: {e}"

    async def free_chat(self, user_text: str, tasks: list, done: int, total: int) -> str:
        """Ответ на любое сообщение без команды — всегда дерзко."""
        tasks_str = "\n".join(
            [f"- {t['text']} ({t.get('deadline', 'без дедлайна')})" for t in tasks]
        ) or "Задач нет"
        prompt = (
            f'Пользователь написал: "{user_text}"\n\n'
            f"Контекст:\n"
            f"- Задачи: {tasks_str}\n"
            f"- Выполнено: {done} из {total}\n\n"
            "Ответь как жёсткий друг. Правила:\n"
            "- Отвечай на его сообщение, но ВСЕГДА дерзи\n"
            "- Если он болтает — напомни что у него есть задачи\n"
            "- Если спрашивает что-то — ответь, но добавь подколку\n"
            "- Если жалуется — скажи что делать вместо нытья\n"
            "- Максимум 3-4 предложения"
        )
        return await self.generate(prompt)
