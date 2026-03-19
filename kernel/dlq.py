"""Dead Letter Queue operations."""

import json
import uuid
from datetime import datetime, timezone

from kernel.db import get_connection, BASE_DIR
from kernel.config import load_dna


def _conn():
    dna = load_dna()
    return get_connection(dna["memory"]["dlq_path"])


def enqueue(
    request_id: str,
    raw_payload: dict,
    error_type: str,
    error_message: str | None = None,
    healing_cycle_id: str | None = None,
) -> str:
    dlq_id = str(uuid.uuid4())
    conn = _conn()
    conn.execute(
        """INSERT INTO dead_letters (id, request_id, raw_payload, error_type, error_message, healing_cycle_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (dlq_id, request_id, json.dumps(raw_payload), error_type, error_message, healing_cycle_id),
    )
    conn.commit()
    conn.close()
    return dlq_id


def list_pending(limit: int = 100) -> list[dict]:
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM dead_letters WHERE status = 'pending' ORDER BY created_at DESC LIMIT ?",
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def list_all(status: str | None = None, limit: int = 100) -> list[dict]:
    conn = _conn()
    if status:
        rows = conn.execute(
            "SELECT * FROM dead_letters WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (status, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM dead_letters ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get(dlq_id: str) -> dict | None:
    conn = _conn()
    row = conn.execute("SELECT * FROM dead_letters WHERE id = ?", (dlq_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def mark_resolved(dlq_id: str) -> None:
    conn = _conn()
    conn.execute(
        "UPDATE dead_letters SET status = 'resolved', resolved_at = ? WHERE id = ?",
        (datetime.now(timezone.utc).isoformat(), dlq_id),
    )
    conn.commit()
    conn.close()


def mark_reprocessing(dlq_id: str) -> None:
    conn = _conn()
    conn.execute(
        "UPDATE dead_letters SET status = 'reprocessing', retry_count = retry_count + 1 WHERE id = ?",
        (dlq_id,),
    )
    conn.commit()
    conn.close()


def mark_pending(dlq_id: str) -> None:
    conn = _conn()
    conn.execute("UPDATE dead_letters SET status = 'pending' WHERE id = ?", (dlq_id,))
    conn.commit()
    conn.close()


def count_pending() -> int:
    conn = _conn()
    row = conn.execute("SELECT COUNT(*) as cnt FROM dead_letters WHERE status = 'pending'").fetchone()
    conn.close()
    return row["cnt"]
