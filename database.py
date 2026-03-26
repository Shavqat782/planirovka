import aiosqlite
import logging
from datetime import datetime, date

DB_PATH = "tasks.db"
logger = logging.getLogger(__name__)


async def init_db():
    """Создание таблиц при первом запуске."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                name TEXT,
                timezone TEXT DEFAULT 'Asia/Dushanbe'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                deadline TEXT,
                done INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()
    logger.info("База данных инициализирована")


async def add_user(user_id: int, username: str = None, name: str = None):
    """Регистрация пользователя."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username, name) VALUES (?, ?, ?)",
            (user_id, username, name)
        )
        await db.commit()


async def add_task(user_id: int, text: str, deadline: str = None) -> int:
    """Добавить задачу, вернуть её ID."""
    # Если deadline пришёл как datetime — конвертируем
    if isinstance(deadline, datetime):
        deadline = deadline.strftime("%Y-%m-%d %H:%M")

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "INSERT INTO tasks (user_id, text, deadline) VALUES (?, ?, ?)",
            (user_id, text, deadline)
        )
        await db.commit()
        return cursor.lastrowid


async def get_tasks_today(user_id: int) -> list:
    """Получить все задачи пользователя за сегодня."""
    today = date.today().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM tasks WHERE user_id = ? AND DATE(created_at) = ?",
            (user_id, today)
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_task_by_id(task_id: int) -> dict | None:
    """Получить задачу по ID."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM tasks WHERE id = ?",
            (task_id,)
        )
        row = await cursor.fetchone()
        return dict(row) if row else None


async def mark_done(task_id: int) -> bool:
    """Отметить задачу выполненной."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE tasks SET done = 1 WHERE id = ? AND done = 0",
            (task_id,)
        )
        await db.commit()
        return cursor.rowcount > 0


async def delete_task(task_id: int) -> bool:
    """Удалить задачу."""
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "DELETE FROM tasks WHERE id = ?",
            (task_id,)
        )
        await db.commit()
        return cursor.rowcount > 0


async def get_stats_today(user_id: int) -> tuple:
    """Статистика дня: (done_count, total_count)."""
    today = date.today().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) FROM tasks WHERE user_id = ? AND DATE(created_at) = ?",
            (user_id, today)
        )
        total = (await cursor.fetchone())[0]

        cursor = await db.execute(
            "SELECT COUNT(*) FROM tasks WHERE user_id = ? AND DATE(created_at) = ? AND done = 1",
            (user_id, today)
        )
        done = (await cursor.fetchone())[0]

    return done, total


async def get_overdue_tasks(user_id: int) -> list:
    """Получить просроченные невыполненные задачи."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM tasks WHERE user_id = ? AND done = 0 AND deadline IS NOT NULL AND deadline < ?",
            (user_id, now)
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def get_stats_week(user_id: int) -> list:
    """Статистика за последние 7 дней."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("""
            SELECT 
                COUNT(*) as total,
                SUM(done) as done_count,
                date(created_at) as day
            FROM tasks 
            WHERE user_id = ? 
              AND created_at >= date('now', '-7 days')
            GROUP BY date(created_at)
            ORDER BY day DESC
        """, (user_id,))
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def add_chat_message(user_id: int, role: str, content: str):
    """Добавить сообщение в историю чата (хранит последние 10)."""
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO chat_history (user_id, role, content) VALUES (?, ?, ?)",
            (user_id, role, content)
        )
        # Храним только последние 10 сообщений
        await db.execute("""
            DELETE FROM chat_history 
            WHERE user_id = ? AND id NOT IN (
                SELECT id FROM chat_history 
                WHERE user_id = ? 
                ORDER BY id DESC LIMIT 10
            )
        """, (user_id, user_id))
        await db.commit()


async def get_chat_history(user_id: int) -> list:
    """Получить историю чата пользователя."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT role, content FROM chat_history WHERE user_id = ? ORDER BY id ASC",
            (user_id,)
        )
        rows = await cursor.fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]
