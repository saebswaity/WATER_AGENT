"""Memory — the cell's brain. SQLite-backed persistent state.

Stores: conversation history, tool call log, key-value state.
"""

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "db" / "memory.db"


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    """Create tables if they don't exist."""
    conn = _conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            cell_id TEXT DEFAULT 'water',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT,
            tool_calls TEXT,
            tool_call_id TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id)
        );

        CREATE TABLE IF NOT EXISTS tool_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT,
            tool_name TEXT NOT NULL,
            tool_args TEXT,
            tool_result TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
    """)
    conn.close()


# ── Conversations ────────────────────────────────────────────

def create_conversation(cell_id: str = "water") -> str:
    conv_id = str(uuid.uuid4())[:8]
    conn = _conn()
    conn.execute(
        "INSERT INTO conversations (id, cell_id, created_at) VALUES (?, ?, ?)",
        (conv_id, cell_id, _now()),
    )
    conn.commit()
    conn.close()
    return conv_id


def get_cell_conversations(cell_id: str, limit: int = 10) -> list[dict]:
    """Get recent conversations for a specific cell."""
    conn = _conn()
    rows = conn.execute(
        """SELECT c.id, c.created_at,
           (SELECT content FROM messages WHERE conversation_id = c.id AND role = 'user' ORDER BY id LIMIT 1) as first_msg
           FROM conversations c WHERE c.cell_id = ? ORDER BY c.created_at DESC LIMIT ?""",
        (cell_id, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_message(conversation_id: str, role: str, content: str | None = None,
                 tool_calls: list | None = None, tool_call_id: str | None = None):
    conn = _conn()
    conn.execute(
        "INSERT INTO messages (conversation_id, role, content, tool_calls, tool_call_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (conversation_id, role, content, json.dumps(tool_calls) if tool_calls else None, tool_call_id, _now()),
    )
    conn.commit()
    conn.close()


def get_messages(conversation_id: str, limit: int = 50) -> list[dict]:
    """Get conversation messages in OpenAI format."""
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?",
        (conversation_id, limit),
    ).fetchall()
    conn.close()

    messages = []
    for r in reversed(rows):
        msg = {"role": r["role"]}
        if r["content"]:
            msg["content"] = r["content"]
        if r["tool_calls"]:
            msg["tool_calls"] = json.loads(r["tool_calls"])
        if r["tool_call_id"]:
            msg["tool_call_id"] = r["tool_call_id"]
        messages.append(msg)
    return messages


def list_conversations(limit: int = 20) -> list[dict]:
    conn = _conn()
    try:
        rows = conn.execute(
            """SELECT c.id, c.created_at,
               (SELECT content FROM messages WHERE conversation_id = c.id AND role = 'user' ORDER BY id LIMIT 1) as first_msg
               FROM conversations c ORDER BY c.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []
    finally:
        conn.close()


# ── Tool log ─────────────────────────────────────────────────

def log_tool(conversation_id: str | None, name: str, args: dict, result: str):
    conn = _conn()
    conn.execute(
        "INSERT INTO tool_log (conversation_id, tool_name, tool_args, tool_result, created_at) VALUES (?, ?, ?, ?, ?)",
        (conversation_id, name, json.dumps(args)[:2000], result[:2000], _now()),
    )
    conn.commit()
    conn.close()


# ── Key-value state ──────────────────────────────────────────

def get_state(key: str) -> str | None:
    conn = _conn()
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else None


def set_state(key: str, value: str):
    conn = _conn()
    conn.execute(
        "INSERT INTO state (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = ?",
        (key, value, _now(), value, _now()),
    )
    conn.commit()
    conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
