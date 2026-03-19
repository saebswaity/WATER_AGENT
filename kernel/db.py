"""Database initialization and connection management."""

import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def get_connection(db_path: str) -> sqlite3.Connection:
    full_path = BASE_DIR / db_path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(full_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_state_db(db_path: str = "db/state.db") -> None:
    conn = get_connection(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS request_log (
            id TEXT PRIMARY KEY,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            raw_payload TEXT NOT NULL,
            capability TEXT,
            status TEXT NOT NULL,
            error_message TEXT,
            transform_output TEXT,
            forward_status INTEGER,
            duration_ms REAL
        );

        CREATE TABLE IF NOT EXISTS healing_cycles (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            trigger_payload_id TEXT,
            lab_branch TEXT,
            attempt_number INTEGER DEFAULT 0,
            llm_confidence REAL,
            golden_test_pass INTEGER,
            diff TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS anomaly_stats (
            field_name TEXT PRIMARY KEY,
            count INTEGER DEFAULT 0,
            mean REAL DEFAULT 0.0,
            m2 REAL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS fingerprints (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key_structure TEXT NOT NULL,
            first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            count INTEGER DEFAULT 1
        );

        CREATE INDEX IF NOT EXISTS idx_request_status ON request_log(status, timestamp);
    """)
    conn.close()


def init_dlq_db(db_path: str = "db/dlq.db") -> None:
    conn = get_connection(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS dead_letters (
            id TEXT PRIMARY KEY,
            request_id TEXT NOT NULL,
            raw_payload TEXT NOT NULL,
            error_type TEXT NOT NULL,
            error_message TEXT,
            status TEXT DEFAULT 'pending',
            healing_cycle_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            resolved_at TIMESTAMP,
            retry_count INTEGER DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_dlq_status ON dead_letters(status);
    """)
    conn.close()


def init_all():
    init_state_db()
    init_dlq_db()
