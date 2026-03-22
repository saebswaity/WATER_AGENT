"""Shared utilities for all tool modules.

Constants, path resolution, security checks, git operations.
"""

import logging
import subprocess
from pathlib import Path

logger = logging.getLogger("water.tools")

# PROJECT_ROOT is where kernel/ lives — cell CANNOT access this
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# WORKSPACE is the cell's entire world — all paths resolve relative to this
WORKSPACE = PROJECT_ROOT / "workspace"

# Memory and notifications paths
MEMORY_DIR = WORKSPACE / "data" / "memory"
NOTIFICATIONS_FILE = WORKSPACE / "data" / "notifications.jsonl"


def _resolve(path: str) -> Path:
    """Resolve a relative path against WORKSPACE (the cell's root)."""
    clean = path.strip()
    if clean.startswith("workspace/"):
        clean = clean[len("workspace/"):]
    elif clean == "workspace":
        clean = "."
    return (WORKSPACE / clean).resolve()


def _is_inside_workspace(p: Path) -> bool:
    """Check if path is inside workspace/."""
    try:
        p.relative_to(WORKSPACE.resolve())
        return True
    except ValueError:
        return False


def _git_commit(message: str) -> None:
    """Auto-commit changes in workspace git repo."""
    try:
        subprocess.run(["git", "add", "-A"], cwd=str(WORKSPACE), capture_output=True, timeout=10)
        subprocess.run(["git", "commit", "-m", message, "--allow-empty-message"],
                       cwd=str(WORKSPACE), capture_output=True, timeout=10)
    except Exception as e:
        logger.warning(f"Git commit failed: {e}")
