"""Payload structure fingerprinting (Semantic Drift Layer C)."""

import json

from kernel.db import get_connection
from kernel.config import load_dna


def _extract_keys(obj: dict, prefix: str = "") -> list[str]:
    """Recursively extract all keys from a nested dict."""
    keys = []
    for k, v in sorted(obj.items()):
        full_key = f"{prefix}.{k}" if prefix else k
        keys.append(full_key)
        if isinstance(v, dict):
            keys.extend(_extract_keys(v, full_key))
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            keys.extend(_extract_keys(v[0], f"{full_key}[]"))
    return keys


def fingerprint(payload: dict) -> str:
    """Return a canonical string representing the key structure of a payload."""
    keys = _extract_keys(payload)
    return "|".join(keys)


def check_and_record(payload: dict) -> dict:
    """Record fingerprint and return drift info."""
    fp = fingerprint(payload)
    dna = load_dna()
    conn = get_connection(dna["memory"]["db_path"])

    existing = conn.execute(
        "SELECT * FROM fingerprints WHERE key_structure = ?", (fp,)
    ).fetchone()

    if existing:
        conn.execute(
            "UPDATE fingerprints SET last_seen = CURRENT_TIMESTAMP, count = count + 1 WHERE id = ?",
            (existing["id"],),
        )
        conn.commit()
        conn.close()
        return {"known": True, "fingerprint": fp, "drift": False}

    # New fingerprint — check if we have ANY existing fingerprints
    any_existing = conn.execute("SELECT COUNT(*) as cnt FROM fingerprints").fetchone()
    is_drift = any_existing["cnt"] > 0

    conn.execute("INSERT INTO fingerprints (key_structure) VALUES (?)", (fp,))
    conn.commit()
    conn.close()

    return {"known": False, "fingerprint": fp, "drift": is_drift}
