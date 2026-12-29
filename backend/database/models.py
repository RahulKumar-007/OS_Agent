"""
Database models and initialization for the Local Filesystem Agent.
Uses aiosqlite for async SQLite operations.
"""
from contextlib import asynccontextmanager
import aiosqlite
import os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "agent.db")


async def get_db() -> aiosqlite.Connection:
    """Get a database connection."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("PRAGMA busy_timeout=5000;")
    return db


@asynccontextmanager
async def open_db():
    """Async context manager that always closes the DB connection."""
    db = await get_db()
    try:
        yield db
    finally:
        await db.close()


async def init_db():
    """Initialize database tables."""
    db = await get_db()
    try:
        await db.executescript("""
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                user_input TEXT NOT NULL,
                goal TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                plan_json TEXT,
                result_json TEXT,
                conversation_id TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS executions (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                tool_name TEXT NOT NULL,
                args_json TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                result_json TEXT,
                error TEXT,
                started_at TEXT,
                completed_at TEXT,
                FOREIGN KEY (task_id) REFERENCES tasks(id)
            );

            CREATE TABLE IF NOT EXISTS permissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path_pattern TEXT NOT NULL,
                permission_type TEXT NOT NULL DEFAULT 'allow',
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL UNIQUE,
                value_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS file_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL UNIQUE,
                filename TEXT NOT NULL,
                extension TEXT,
                size_bytes INTEGER,
                modified_at TEXT,
                hash TEXT,
                indexed_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS conversation_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                task_id TEXT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (conversation_id) REFERENCES conversations(id)
            );

            CREATE TABLE IF NOT EXISTS undo_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                original_tool TEXT NOT NULL,
                inverse_tool TEXT NOT NULL,
                inverse_args_json TEXT NOT NULL,
                reverted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS background_jobs (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                instruction TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'agent_task',
                folder_path TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                progress_current INTEGER NOT NULL DEFAULT 0,
                progress_total INTEGER NOT NULL DEFAULT 0,
                current_step TEXT,
                thinking_json TEXT,
                summaries_json TEXT,
                report_markdown TEXT,
                report_path TEXT,
                spoken_summary TEXT,
                error TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                completed_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
            CREATE INDEX IF NOT EXISTS idx_executions_task_id ON executions(task_id);
            CREATE INDEX IF NOT EXISTS idx_file_index_extension ON file_index(extension);
            CREATE INDEX IF NOT EXISTS idx_file_index_path ON file_index(path);
            CREATE INDEX IF NOT EXISTS idx_conv_turns_conv_id ON conversation_turns(conversation_id);
            CREATE INDEX IF NOT EXISTS idx_undo_log_task_id ON undo_log(task_id);
            CREATE INDEX IF NOT EXISTS idx_bg_jobs_status ON background_jobs(status);
            CREATE INDEX IF NOT EXISTS idx_bg_jobs_created ON background_jobs(created_at DESC);
        """)
        # Migrate existing tasks table safely if conversation_id column is missing
        cursor = await db.execute("PRAGMA table_info(tasks)")
        cols = {row[1] for row in await cursor.fetchall()}
        if "conversation_id" not in cols:
            await db.execute("ALTER TABLE tasks ADD COLUMN conversation_id TEXT")
        await db.commit()
    finally:
        await db.close()


async def get_setting(key: str, default=None):
    """Retrieve a persisted JSON setting from SQLite."""
    import json as _json
    db = await get_db()
    try:
        cur = await db.execute("SELECT value_json FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        if not row:
            return default
        return _json.loads(row[0])
    except Exception:
        return default
    finally:
        await db.close()


async def set_setting(key: str, value) -> None:
    """Persist a JSON-serializable setting into SQLite."""
    import json as _json
    now = datetime.now().isoformat()
    db = await get_db()
    try:
        await db.execute(
            """INSERT INTO settings (key, value_json, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
            (key, _json.dumps(value), now),
        )
        await db.commit()
    finally:
        await db.close()
