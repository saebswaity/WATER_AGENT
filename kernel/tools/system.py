"""System tools — wait, notify, memory, healthcheck, retry, audit_log, configure, lab, create_agent."""

import asyncio
import datetime
import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

import yaml

from kernel.tools._base import (
    logger, WORKSPACE, PROJECT_ROOT, MEMORY_DIR, NOTIFICATIONS_FILE, _git_commit,
)


# ── Memory tools ─────────────────────────────────────────────

def tool_remember(topic: str, fact: str) -> str:
    """Save a fact to long-term memory under a topic."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    safe_topic = topic.strip().lower().replace(" ", "_").replace("/", "_")
    if not safe_topic:
        return "Error: topic cannot be empty"
    path = MEMORY_DIR / f"{safe_topic}.md"
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = f"\n- [{timestamp}] {fact.strip()}\n"
    with open(path, "a", encoding="utf-8") as f:
        if path.stat().st_size == 0 if path.exists() else True:
            f.write(f"# {topic.strip()}\n")
        f.write(entry)
    _git_commit(f"remember: {safe_topic}")
    logger.info(f"Remembered: {safe_topic} — {fact[:50]}")
    return f"OK: saved to memory/{safe_topic}.md"


def tool_recall(topic: str = "") -> str:
    """Recall memories. Empty topic = list all topics."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    if not topic.strip():
        files = sorted(MEMORY_DIR.glob("*.md"))
        if not files:
            return "No memories saved yet. Use remember(topic, fact) to save something."
        lines = ["Saved memory topics:"]
        for f in files:
            size = f.stat().st_size
            line_count = len(f.read_text(errors="replace").strip().split("\n"))
            lines.append(f"  - {f.stem} ({line_count} entries, {size}b)")
        return "\n".join(lines)
    safe_topic = topic.strip().lower().replace(" ", "_").replace("/", "_")
    path = MEMORY_DIR / f"{safe_topic}.md"
    if not path.exists():
        return f"No memories found for topic '{topic}'. Available: " + ", ".join(
            f.stem for f in sorted(MEMORY_DIR.glob("*.md"))
        ) or "none"
    return path.read_text(encoding="utf-8", errors="replace")


def tool_forget(topic: str) -> str:
    """Delete all memories for a topic."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    safe_topic = topic.strip().lower().replace(" ", "_").replace("/", "_")
    path = MEMORY_DIR / f"{safe_topic}.md"
    if not path.exists():
        return f"No memories found for topic '{topic}'"
    path.unlink()
    _git_commit(f"forget: {safe_topic}")
    logger.info(f"Forgot: {safe_topic}")
    return f"OK: deleted memory/{safe_topic}.md"


# ── Utility tools ────────────────────────────────────────────

async def tool_wait(seconds: float) -> str:
    """Wait/sleep for a number of seconds. Max 300s."""
    seconds = min(max(float(seconds), 0.1), 300)
    await asyncio.sleep(seconds)
    return f"OK: waited {seconds}s"


def tool_notify(message: str, level: str = "info") -> str:
    """Send a notification to the user's browser."""
    if level not in ("info", "success", "warning", "error"):
        level = "info"
    NOTIFICATIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "message": message,
        "level": level,
        "timestamp": datetime.datetime.now().isoformat(),
    }
    with open(NOTIFICATIONS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    logger.info(f"Notification: [{level}] {message[:60]}")
    return f"OK: notification sent — '{message[:80]}'"


# ── NEW: healthcheck ─────────────────────────────────────────

def tool_healthcheck() -> str:
    """Run self-diagnostics. Returns system status: disk, database, API, git."""
    report = {}

    # Disk usage
    try:
        total, used, free = shutil.disk_usage(str(WORKSPACE))
        report["disk"] = {
            "total_mb": round(total / 1024 / 1024),
            "used_mb": round(used / 1024 / 1024),
            "free_mb": round(free / 1024 / 1024),
            "percent_used": round(used / total * 100, 1),
        }
    except Exception as e:
        report["disk"] = f"Error: {e}"

    # Workspace size
    try:
        ws_size = sum(f.stat().st_size for f in WORKSPACE.rglob("*") if f.is_file() and ".git" not in str(f))
        report["workspace_mb"] = round(ws_size / 1024 / 1024, 2)
    except Exception:
        report["workspace_mb"] = "unknown"

    # SQLite health
    try:
        import sqlite3
        db_path = WORKSPACE.parent / "db" / "memory.db"
        if db_path.exists():
            conn = sqlite3.connect(str(db_path))
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            report["database"] = integrity  # "ok" if healthy
            # Count records
            try:
                msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
                tool_count = conn.execute("SELECT COUNT(*) FROM tool_log").fetchone()[0]
                report["db_records"] = {"messages": msg_count, "tool_calls": tool_count}
            except Exception:
                pass
            conn.close()
        else:
            report["database"] = "no database file"
    except Exception as e:
        report["database"] = f"Error: {e}"

    # API key
    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    report["api_key"] = "set" if api_key else "MISSING"

    # SearXNG
    searxng_url = os.environ.get("SEARXNG_URL", "")
    if searxng_url:
        try:
            import httpx
            r = httpx.get(f"{searxng_url}/healthz", timeout=3)
            report["searxng"] = "ok" if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception:
            report["searxng"] = "unreachable"
    else:
        report["searxng"] = "not configured"

    # Git status
    try:
        r = subprocess.run(["git", "log", "--oneline", "-1"], capture_output=True, text=True,
                           timeout=5, cwd=str(WORKSPACE))
        report["git_last_commit"] = r.stdout.strip()
        r2 = subprocess.run(["git", "rev-list", "--count", "HEAD"], capture_output=True, text=True,
                            timeout=5, cwd=str(WORKSPACE))
        report["git_total_commits"] = int(r2.stdout.strip()) if r2.stdout.strip().isdigit() else "unknown"
    except Exception:
        report["git"] = "error"

    return json.dumps(report, indent=2)


# ── NEW: audit_log ───────────────────────────────────────────

def tool_audit_log(last_n: int = 20, tool_filter: str = "", errors_only: bool = False) -> str:
    """Query your own tool call history. Useful for debugging and seeing what you did."""
    try:
        import sqlite3
        db_path = WORKSPACE.parent / "db" / "memory.db"
        if not db_path.exists():
            return "No tool log found (database not initialized)"

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row

        query = "SELECT tool_name, tool_args, tool_result, created_at FROM tool_log"
        conditions = []
        params = []

        if tool_filter:
            conditions.append("tool_name = ?")
            params.append(tool_filter)
        if errors_only:
            conditions.append("tool_result LIKE 'Error%'")

        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += f" ORDER BY id DESC LIMIT {min(last_n, 100)}"

        rows = conn.execute(query, params).fetchall()
        conn.close()

        if not rows:
            return "No matching tool calls found."

        lines = [f"Last {len(rows)} tool calls" + (f" (filter: {tool_filter})" if tool_filter else "") + ":"]
        for row in reversed(rows):
            args_preview = row["tool_args"][:80] if row["tool_args"] else ""
            result_preview = row["tool_result"][:100] if row["tool_result"] else ""
            is_error = result_preview.startswith("Error")
            marker = "✗" if is_error else "✓"
            lines.append(f"  {marker} [{row['created_at']}] {row['tool_name']}({args_preview})")
            lines.append(f"    → {result_preview}")
        return "\n".join(lines)
    except Exception as e:
        return f"Error reading audit log: {e}"


# ── NEW: retry ───────────────────────────────────────────────

async def tool_retry(tool_name: str, tool_args: dict, max_attempts: int = 3, backoff: float = 2) -> str:
    """Retry a tool call with exponential backoff. Stops on first success (no 'Error:' prefix)."""
    # Import execute from package (avoid circular import)
    from kernel.tools import execute

    max_attempts = min(max(int(max_attempts), 1), 5)
    backoff = min(max(float(backoff), 0.5), 10)
    last_result = ""

    for attempt in range(max_attempts):
        result = await execute(tool_name, tool_args)
        if not result.startswith("Error"):
            return result
        last_result = result
        if attempt < max_attempts - 1:
            wait_time = backoff ** attempt
            logger.info(f"Retry {attempt + 1}/{max_attempts} for {tool_name}, waiting {wait_time}s")
            await asyncio.sleep(wait_time)

    return f"All {max_attempts} attempts failed. Last error: {last_result}"


# ── NEW: configure ────────────────────────────────────────────

CELLS_DIR = PROJECT_ROOT / "cells"


def tool_configure(cell_id: str = "", **kwargs) -> str:
    """Modify a cell's configuration. Can change: temperature, max_tokens, model, purpose, tools.
    If cell_id is empty, modifies the current cell.
    """
    if not cell_id:
        return "Error: cell_id is required (e.g. 'water', 'builder')"

    cell_file = CELLS_DIR / f"{cell_id}.yaml"
    if not cell_file.exists():
        available = [f.stem for f in CELLS_DIR.glob("*.yaml")] if CELLS_DIR.exists() else []
        return f"Error: cell '{cell_id}' not found. Available: {', '.join(available) or 'none'}"

    try:
        config = yaml.safe_load(cell_file.read_text())
    except Exception as e:
        return f"Error reading cell config: {e}"

    changes = []

    if "temperature" in kwargs and kwargs["temperature"] is not None:
        temp = float(kwargs["temperature"])
        temp = max(0.0, min(2.0, temp))
        config.setdefault("llm", {})["temperature"] = temp
        changes.append(f"temperature={temp}")

    if "max_tokens" in kwargs and kwargs["max_tokens"] is not None:
        mt = int(kwargs["max_tokens"])
        mt = max(100, min(32000, mt))
        config.setdefault("llm", {})["max_tokens"] = mt
        changes.append(f"max_tokens={mt}")

    if "model" in kwargs and kwargs["model"]:
        config.setdefault("llm", {})["model"] = kwargs["model"]
        changes.append(f"model={kwargs['model']}")

    if "purpose" in kwargs and kwargs["purpose"]:
        config["purpose"] = kwargs["purpose"]
        changes.append(f"purpose='{kwargs['purpose'][:60]}'")

    if "tools" in kwargs and kwargs["tools"] is not None:
        config["tools"] = kwargs["tools"]
        changes.append(f"tools={kwargs['tools']}")

    if not changes:
        # No changes — return current config
        return f"Current config for '{cell_id}':\n{yaml.dump(config, default_flow_style=False)}"

    cell_file.write_text(yaml.dump(config, default_flow_style=False))
    logger.info(f"Cell '{cell_id}' configured: {', '.join(changes)}")
    return f"OK: cell '{cell_id}' updated — {', '.join(changes)}"


# ── NEW: lab (git branch workspace isolation) ─────────────────

def tool_lab(action: str, name: str = "") -> str:
    """Lab mode — safe experimentation using git branches.
    Actions:
      'start' <name> — create a new branch and switch to it
      'status'       — show current branch and changes
      'merge' <name> — merge branch back to main (keep the work)
      'discard' <name> — delete branch and restore main (throw it away)
      'list'         — list all lab branches
    """
    def _git(args):
        r = subprocess.run(["git"] + args, capture_output=True, text=True,
                           timeout=10, cwd=str(WORKSPACE))
        return r.stdout.strip(), r.stderr.strip(), r.returncode

    safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', name.strip())[:50] if name else ""

    if action == "start":
        if not safe_name:
            return "Error: lab name is required (e.g. lab('start', 'redesign-ui'))"
        # Commit any pending changes
        _git_commit("auto-save before lab")
        # Create and switch to branch
        out, err, code = _git(["checkout", "-b", f"lab/{safe_name}"])
        if code != 0:
            if "already exists" in err:
                return f"Error: lab '{safe_name}' already exists. Use a different name or discard it first."
            return f"Error: {err}"
        logger.info(f"Lab started: {safe_name}")
        return f"OK: lab '{safe_name}' started. You're now on branch lab/{safe_name}. Experiment freely!"

    elif action == "status":
        branch_out, _, _ = _git(["branch", "--show-current"])
        status_out, _, _ = _git(["status", "--short"])
        log_out, _, _ = _git(["log", "--oneline", "-5"])
        is_lab = branch_out.startswith("lab/")
        return (
            f"Branch: {branch_out}" + (" (lab)" if is_lab else " (main)") + "\n"
            f"Changes:\n{status_out or '  (clean)'}\n"
            f"Recent commits:\n{log_out}"
        )

    elif action == "merge":
        if not safe_name:
            return "Error: lab name is required"
        branch = f"lab/{safe_name}"
        # Commit pending work
        _git_commit(f"lab work: {safe_name}")
        # Switch to main
        current, _, _ = _git(["branch", "--show-current"])
        main_branch = "master"  # detect actual main branch
        for candidate in ["main", "master"]:
            _, _, code = _git(["rev-parse", "--verify", candidate])
            if code == 0:
                main_branch = candidate
                break
        _git(["checkout", main_branch])
        # Merge
        out, err, code = _git(["merge", branch, "--no-edit"])
        if code != 0:
            # Conflict — go back to lab branch
            _git(["merge", "--abort"])
            _git(["checkout", branch])
            return f"Error: merge conflict. Still on lab/{safe_name}. Resolve manually or discard."
        # Delete branch
        _git(["branch", "-d", branch])
        logger.info(f"Lab merged: {safe_name}")
        return f"OK: lab '{safe_name}' merged into {main_branch}. Work is now permanent."

    elif action == "discard":
        if not safe_name:
            return "Error: lab name is required"
        branch = f"lab/{safe_name}"
        # Switch to main first
        current, _, _ = _git(["branch", "--show-current"])
        main_branch = "master"
        for candidate in ["main", "master"]:
            _, _, code = _git(["rev-parse", "--verify", candidate])
            if code == 0:
                main_branch = candidate
                break
        if current == branch:
            _git(["checkout", main_branch])
        # Force delete
        out, err, code = _git(["branch", "-D", branch])
        if code != 0:
            return f"Error: {err}"
        logger.info(f"Lab discarded: {safe_name}")
        return f"OK: lab '{safe_name}' discarded. Back on {main_branch}."

    elif action == "list":
        out, _, _ = _git(["branch", "--list", "lab/*"])
        if not out:
            return "No active labs. Use lab('start', 'name') to create one."
        labs = [b.strip().replace("lab/", "") for b in out.split("\n") if b.strip()]
        current, _, _ = _git(["branch", "--show-current"])
        lines = ["Active labs:"]
        for lab in labs:
            marker = " ← (current)" if current == f"lab/{lab}" else ""
            lines.append(f"  - {lab}{marker}")
        return "\n".join(lines)

    else:
        return "Error: unknown action. Use: start, status, merge, discard, list"


# ── Sub-agent tool ───────────────────────────────────────────

async def tool_create_agent(task: str, tools_list: list[str] | None = None,
                            budget: int = 10, cell_id: str = "sub") -> str:
    """Spawn a sub-agent to do a task. Like a function call but the function is an LLM."""
    from kernel import agent

    sub_cell = {
        "name": f"sub-{cell_id}",
        "version": "0.1.0",
        "purpose": task,
        "_id": f"sub-{cell_id}",
        "llm": {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-3-flash-preview",
            "max_tokens": 4000,
            "temperature": 0.2,
        },
    }
    if tools_list:
        sub_cell["tools"] = tools_list

    logger.info(f"SUB-AGENT spawned: purpose='{task[:60]}', budget={budget}, tools={tools_list}")

    try:
        result = await agent.run(
            message=task,
            cell_id=f"sub-{cell_id}",
            _cell_override=sub_cell,
            _max_tools=budget,
        )
        reply = result.get("reply", "(no response)")
        actions = result.get("actions", [])
        actions_str = "\n".join(f"  - {a}" for a in actions) if actions else "  (none)"
        logger.info(f"SUB-AGENT done: {len(actions)} actions, reply={reply[:60]}")
        return f"Sub-agent completed.\nActions:\n{actions_str}\n\nResult:\n{reply}"
    except Exception as e:
        logger.error(f"SUB-AGENT error: {e}")
        return f"Sub-agent failed: {e}"
