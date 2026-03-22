"""Tools package — the cell's hands.

Split into modules:
  _base.py  — shared utilities (WORKSPACE, path resolution, git)
  core.py   — file ops: read, write, edit, append, run, search, diff, checkpoint, rollback
  web.py    — internet: web_search, web_fetch, browse, http_request, download, render_html
  system.py — system: wait, notify, memory, healthcheck, retry, audit_log, create_agent
"""

import json
import logging
import subprocess
import sys
from urllib.parse import urlparse, parse_qs

# ── Re-export shared constants ────────────────────────────────
from kernel.tools._base import (
    PROJECT_ROOT, WORKSPACE, MEMORY_DIR, NOTIFICATIONS_FILE,
    _resolve, _is_inside_workspace, _git_commit, logger,
)

# ── Re-export all tool functions ──────────────────────────────
from kernel.tools.core import (
    tool_read, tool_write, tool_edit, tool_append, tool_run,
    tool_search, tool_diff, tool_checkpoint, tool_rollback,
)
from kernel.tools.web import (
    tool_web_search, tool_web_fetch, tool_browse,
    tool_http_request, tool_download, tool_render_html,
)
from kernel.tools.system import (
    tool_remember, tool_recall, tool_forget,
    tool_wait, tool_notify,
    tool_healthcheck, tool_audit_log, tool_retry,
    tool_configure, tool_lab,
    tool_create_agent,
)


# ── Workspace git init ────────────────────────────────────────

def init_workspace_git():
    """Initialize git repo in workspace/ if it doesn't exist."""
    git_dir = WORKSPACE / ".git"
    if not git_dir.exists():
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        for d in ("pages", "tools", "uploads", "data"):
            (WORKSPACE / d).mkdir(exist_ok=True)
        subprocess.run(["git", "init"], cwd=str(WORKSPACE), capture_output=True)
        subprocess.run(["git", "commit", "--allow-empty", "-m", "Cell born"],
                       cwd=str(WORKSPACE), capture_output=True)
        logger.info("Workspace git initialized")


# ── Tool schemas for LLM ──────────────────────────────────────

CORE_TOOLS = [
    # File operations
    {"type": "function", "function": {
        "name": "read",
        "description": "Read a file or list a directory. Paths are relative to your workspace root.",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "Relative path (e.g. 'pages/index.html', '.')"},
        }},
    }},
    {"type": "function", "function": {
        "name": "write",
        "description": "Create or overwrite a file. Auto-commits to git.",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "Path (e.g. 'pages/app.html')"},
            "content": {"type": "string", "description": "Full file content"},
        }},
    }},
    {"type": "function", "function": {
        "name": "edit",
        "description": "Edit a file by finding and replacing a specific string. The old_string must appear exactly ONCE. Read the file first.",
        "parameters": {"type": "object", "required": ["path", "old_string", "new_string"], "properties": {
            "path": {"type": "string", "description": "Path to file"},
            "old_string": {"type": "string", "description": "Exact text to find (must be unique)"},
            "new_string": {"type": "string", "description": "Replacement text"},
        }},
    }},
    {"type": "function", "function": {
        "name": "append",
        "description": "Append content to the end of a file. Creates the file if it doesn't exist.",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "Path to file"},
            "content": {"type": "string", "description": "Content to append"},
        }},
    }},
    {"type": "function", "function": {
        "name": "run",
        "description": "Run a shell command. Working directory is your workspace root.",
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string", "description": "Shell command"},
        }},
    }},
    {"type": "function", "function": {
        "name": "search",
        "description": "Search for files (glob: *.html) or text inside files.",
        "parameters": {"type": "object", "required": ["pattern"], "properties": {
            "pattern": {"type": "string", "description": "Glob pattern or text to search"},
            "path": {"type": "string", "description": "Directory to search (default: root)", "default": "."},
        }},
    }},
    {"type": "function", "function": {
        "name": "diff",
        "description": "Show differences. No args = git diff. Two paths = compare files.",
        "parameters": {"type": "object", "required": [], "properties": {
            "path": {"type": "string", "description": "File path (or empty for git diff)", "default": ""},
            "path2": {"type": "string", "description": "Second file to compare (optional)", "default": ""},
        }},
    }},
    {"type": "function", "function": {
        "name": "checkpoint",
        "description": "Create a named save-point (git tag). Use before risky operations so you can rollback if something breaks.",
        "parameters": {"type": "object", "required": ["label"], "properties": {
            "label": {"type": "string", "description": "Name for this checkpoint (e.g. 'pre-redesign', 'working-state')"},
        }},
    }},
    {"type": "function", "function": {
        "name": "rollback",
        "description": "Restore workspace to a named checkpoint. Undoes all changes since that save-point.",
        "parameters": {"type": "object", "required": ["label"], "properties": {
            "label": {"type": "string", "description": "Checkpoint name to restore to"},
        }},
    }},

    # Internet tools
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the internet (SearXNG/Google/Bing). For current events, follow up with web_fetch on the top URL.",
        "parameters": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": "Search query"},
            "max_results": {"type": "integer", "description": "Number of results (default 5)", "default": 5},
        }},
    }},
    {"type": "function", "function": {
        "name": "web_fetch",
        "description": "Fetch a URL with simple HTTP GET (no JS). Fast, good for APIs and static pages.",
        "parameters": {"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "URL to fetch"},
        }},
    }},
    {"type": "function", "function": {
        "name": "browse",
        "description": "Browse a URL with a real browser (Playwright). Renders JavaScript. Use for SPAs and JS-heavy sites.",
        "parameters": {"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "URL to browse"},
            "action": {"type": "string", "description": "'read' (default) or 'screenshot'", "default": "read"},
        }},
    }},
    {"type": "function", "function": {
        "name": "http_request",
        "description": "Make an HTTP request with any method. For APIs, webhooks, REST endpoints.",
        "parameters": {"type": "object", "required": ["method", "url"], "properties": {
            "method": {"type": "string", "description": "HTTP method: GET, POST, PUT, DELETE, PATCH"},
            "url": {"type": "string", "description": "URL to request"},
            "body": {"type": "string", "description": "Request body (JSON or text)", "default": ""},
            "headers": {"type": "object", "description": "Extra headers", "default": {}},
        }},
    }},
    {"type": "function", "function": {
        "name": "download",
        "description": "Download a file from URL and save to workspace. For images, PDFs, binaries.",
        "parameters": {"type": "object", "required": ["url", "path"], "properties": {
            "url": {"type": "string", "description": "URL to download from"},
            "path": {"type": "string", "description": "Where to save (e.g. 'images/photo.jpg')"},
        }},
    }},
    {"type": "function", "function": {
        "name": "render_html",
        "description": "Render HTML to PNG or PDF. Source can be a workspace file path or raw HTML. Use to see your pages, generate social cards, create PDF reports.",
        "parameters": {"type": "object", "required": ["source"], "properties": {
            "source": {"type": "string", "description": "File path (e.g. 'pages/card.html') or raw HTML string"},
            "output": {"type": "string", "description": "Output path (e.g. 'data/card.png' or 'data/report.pdf')", "default": "data/render.png"},
            "width": {"type": "integer", "description": "Viewport width in pixels", "default": 1280},
            "height": {"type": "integer", "description": "Viewport height in pixels", "default": 720},
        }},
    }},

    # System tools
    {"type": "function", "function": {
        "name": "wait",
        "description": "Wait/sleep for N seconds. For timing, polling, async patterns. Max 300s.",
        "parameters": {"type": "object", "required": ["seconds"], "properties": {
            "seconds": {"type": "number", "description": "Seconds to wait (0.1 to 300)"},
        }},
    }},
    {"type": "function", "function": {
        "name": "notify",
        "description": "Send a notification to the user's browser.",
        "parameters": {"type": "object", "required": ["message"], "properties": {
            "message": {"type": "string", "description": "Notification message"},
            "level": {"type": "string", "description": "Severity: info, success, warning, error", "default": "info"},
        }},
    }},
    {"type": "function", "function": {
        "name": "healthcheck",
        "description": "Run self-diagnostics. Returns disk usage, database health, API key status, git info, SearXNG status.",
        "parameters": {"type": "object", "required": [], "properties": {}},
    }},
    {"type": "function", "function": {
        "name": "audit_log",
        "description": "Query your own tool call history. See what you did, find errors, debug issues.",
        "parameters": {"type": "object", "required": [], "properties": {
            "last_n": {"type": "integer", "description": "Number of recent calls to show (default 20, max 100)", "default": 20},
            "tool_filter": {"type": "string", "description": "Filter by tool name (e.g. 'write', 'run')", "default": ""},
            "errors_only": {"type": "boolean", "description": "Only show failed tool calls", "default": False},
        }},
    }},
    {"type": "function", "function": {
        "name": "retry",
        "description": "Retry a tool call with exponential backoff. Use when a tool fails due to transient errors (network, rate limits).",
        "parameters": {"type": "object", "required": ["tool_name", "tool_args"], "properties": {
            "tool_name": {"type": "string", "description": "Name of the tool to retry"},
            "tool_args": {"type": "object", "description": "Arguments to pass to the tool"},
            "max_attempts": {"type": "integer", "description": "Max retry attempts (1-5, default 3)", "default": 3},
            "backoff": {"type": "number", "description": "Backoff multiplier in seconds (default 2)", "default": 2},
        }},
    }},

    # Self-modification tools
    {"type": "function", "function": {
        "name": "configure",
        "description": "Modify a cell's config (temperature, max_tokens, model, purpose, tools). Pass cell_id and any fields to change. No fields = show current config.",
        "parameters": {"type": "object", "required": ["cell_id"], "properties": {
            "cell_id": {"type": "string", "description": "Cell to configure (e.g. 'water', 'builder')"},
            "temperature": {"type": "number", "description": "LLM temperature (0.0-2.0)"},
            "max_tokens": {"type": "integer", "description": "Max response tokens (100-32000)"},
            "model": {"type": "string", "description": "Model ID (e.g. 'google/gemini-3-flash-preview')"},
            "purpose": {"type": "string", "description": "Cell's purpose description"},
            "tools": {"type": "array", "items": {"type": "string"}, "description": "Allowed tools list"},
        }},
    }},
    {"type": "function", "function": {
        "name": "lab",
        "description": "Lab mode — safe experimentation using git branches. Start a lab, experiment freely, then merge (keep) or discard (throw away). Actions: start, status, merge, discard, list.",
        "parameters": {"type": "object", "required": ["action"], "properties": {
            "action": {"type": "string", "description": "start, status, merge, discard, or list"},
            "name": {"type": "string", "description": "Lab name (for start/merge/discard)", "default": ""},
        }},
    }},

    # Memory tools
    {"type": "function", "function": {
        "name": "remember",
        "description": "Save a fact to long-term memory. Persists across conversations.",
        "parameters": {"type": "object", "required": ["topic", "fact"], "properties": {
            "topic": {"type": "string", "description": "Memory category"},
            "fact": {"type": "string", "description": "The fact to remember"},
        }},
    }},
    {"type": "function", "function": {
        "name": "recall",
        "description": "Recall memories. Pass a topic to read, or empty to list all.",
        "parameters": {"type": "object", "required": [], "properties": {
            "topic": {"type": "string", "description": "Topic to recall (empty = list all)", "default": ""},
        }},
    }},
    {"type": "function", "function": {
        "name": "forget",
        "description": "Delete all memories for a topic.",
        "parameters": {"type": "object", "required": ["topic"], "properties": {
            "topic": {"type": "string", "description": "Topic to forget"},
        }},
    }},

    # Agent tools
    {"type": "function", "function": {
        "name": "create_agent",
        "description": "Spawn a sub-agent to do a task. Multiple calls run in PARALLEL. Like a function call but the function is an LLM.",
        "parameters": {"type": "object", "required": ["task"], "properties": {
            "task": {"type": "string", "description": "What the sub-agent should do"},
            "tools": {"type": "array", "items": {"type": "string"}, "description": "Tools the sub-agent can use", "default": ["read", "write", "search", "web_search", "web_fetch"]},
            "budget": {"type": "integer", "description": "Max tool calls (default 10)", "default": 10},
        }},
    }},
]


# ── Tool dispatch ─────────────────────────────────────────────

SYNC_REGISTRY = {
    "read":       lambda args: tool_read(args["path"]),
    "write":      lambda args: tool_write(args["path"], args["content"]),
    "edit":       lambda args: tool_edit(args["path"], args["old_string"], args["new_string"]),
    "append":     lambda args: tool_append(args["path"], args["content"]),
    "search":     lambda args: tool_search(args["pattern"], args.get("path", ".")),
    "diff":       lambda args: tool_diff(args.get("path", ""), args.get("path2", "")),
    "checkpoint": lambda args: tool_checkpoint(args["label"]),
    "rollback":   lambda args: tool_rollback(args["label"]),
    "web_search": lambda args: tool_web_search(args["query"], args.get("max_results", 5)),
    "remember":   lambda args: tool_remember(args["topic"], args["fact"]),
    "recall":     lambda args: tool_recall(args.get("topic", "")),
    "forget":     lambda args: tool_forget(args["topic"]),
    "notify":     lambda args: tool_notify(args["message"], args.get("level", "info")),
    "healthcheck": lambda args: tool_healthcheck(),
    "audit_log":  lambda args: tool_audit_log(args.get("last_n", 20), args.get("tool_filter", ""), args.get("errors_only", False)),
    "configure":  lambda args: tool_configure(args.get("cell_id", ""), **{k: args[k] for k in args if k != "cell_id"}),
    "lab":        lambda args: tool_lab(args["action"], args.get("name", "")),
}

ASYNC_REGISTRY = {
    "run":          lambda args: tool_run(args["command"]),
    "web_fetch":    lambda args: tool_web_fetch(args["url"]),
    "browse":       lambda args: tool_browse(args["url"], args.get("action", "read")),
    "http_request": lambda args: tool_http_request(args["method"], args["url"], args.get("body", ""), args.get("headers")),
    "download":     lambda args: tool_download(args["url"], args["path"]),
    "render_html":  lambda args: tool_render_html(args["source"], args.get("output", "data/render.png"), args.get("width", 1280), args.get("height", 720)),
    "wait":         lambda args: tool_wait(args.get("seconds", 1)),
    "retry":        lambda args: tool_retry(args["tool_name"], args.get("tool_args", {}), args.get("max_attempts", 3), args.get("backoff", 2)),
    "create_agent": lambda args: tool_create_agent(args["task"], args.get("tools"), args.get("budget", 10)),
}


# ── Tool purity (functional classification) ───────────────────
# Pure tools: read-only, no side effects — safe to run concurrently
# Impure tools: mutate workspace/state — must run sequentially, in order
PURE_TOOLS = frozenset({
    # Read-only filesystem
    "read", "search", "diff", "recall", "healthcheck", "audit_log",
    # Network I/O (no local mutation)
    "web_search", "web_fetch", "browse", "http_request",
    # Independent execution context
    "create_agent", "render_html",
    # Utility (no side effects)
    "wait",
})
# Everything else is impure: write, edit, append, run, download,
# remember, forget, notify, checkpoint, rollback, configure, lab, retry


def is_pure(tool_name: str) -> bool:
    """Check if a tool is pure (safe to parallelize)."""
    return tool_name in PURE_TOOLS


def get_custom_tools() -> list[dict]:
    """Load custom tool schemas from workspace/tools/*.json."""
    tools_dir = WORKSPACE / "tools"
    if not tools_dir.exists():
        return []
    schemas = []
    for f in sorted(tools_dir.glob("*.json")):
        try:
            raw = json.loads(f.read_text())
            if "type" in raw and raw.get("type") == "function" and "function" in raw:
                schemas.append(raw)
            elif "name" in raw:
                schemas.append({"type": "function", "function": {
                    "name": raw["name"],
                    "description": raw.get("description", ""),
                    "parameters": raw.get("parameters", {"type": "object", "properties": {}}),
                }})
        except Exception:
            logger.warning(f"Failed to load custom tool: {f.name}")
    return schemas


def get_all_tools() -> list[dict]:
    return CORE_TOOLS + get_custom_tools()


async def execute(name: str, args: dict) -> str:
    """Execute a tool by name."""
    # Handle old "web" tool calls (LLM hallucination backward compat)
    if name == "web":
        url = args.get("url", "")
        if url:
            q = parse_qs(urlparse(url).query).get("q", [""])[0] or url
            return tool_web_search(q, 5)
        return tool_web_search(args.get("query", ""), 5)

    # Async tools
    if name in ASYNC_REGISTRY:
        return await ASYNC_REGISTRY[name](args)

    # Sync tools
    if name in SYNC_REGISTRY:
        return SYNC_REGISTRY[name](args)

    # Custom tools (workspace/tools/<name>.py)
    return _run_custom(name, args)


def _run_custom(name: str, args: dict) -> str:
    """Run a custom tool (workspace/tools/<name>.py)."""
    handler = WORKSPACE / "tools" / f"{name}.py"
    if not handler.exists():
        return f"Error: unknown tool '{name}'"
    try:
        r = subprocess.run(
            [sys.executable, str(handler)],
            input=json.dumps(args), capture_output=True, text=True,
            timeout=30, cwd=str(WORKSPACE),
        )
        if r.returncode != 0:
            return f"Error: {r.stderr[:500]}"
        return r.stdout.strip()[:5000]
    except Exception as e:
        return f"Error: {e}"
