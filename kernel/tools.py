"""Core tools — the cell's hands. 6 immutable tools.

read       — read files (workspace + kernel readable, .env blocked)
write      — create/edit files (workspace ONLY, auto git commit)
run        — shell commands (cwd = workspace)
search     — find files or content
web_search — search internet (DuckDuckGo)
web_fetch  — fetch a specific URL
"""

import json
import logging
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, parse_qs

logger = logging.getLogger("water.tools")

CELL_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = CELL_ROOT / "workspace"

# Files the cell must NEVER read
BLOCKED_READS = {".env", ".env.local", ".env.production"}

# Directories the cell can WRITE to (nothing else)
WRITABLE_ROOTS = {WORKSPACE.resolve()}


def _resolve(path: str) -> Path:
    """Resolve a relative path against cell root."""
    return (CELL_ROOT / path).resolve()


def _is_inside_cell(p: Path) -> bool:
    """Check if path is inside the cell root."""
    try:
        p.relative_to(CELL_ROOT.resolve())
        return True
    except ValueError:
        return False


def _is_writable(p: Path) -> bool:
    """Check if path is inside a writable directory."""
    for root in WRITABLE_ROOTS:
        try:
            p.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _is_blocked_read(p: Path) -> bool:
    """Check if this file is blocked from reading."""
    return p.name in BLOCKED_READS


def _git_commit(message: str) -> None:
    """Auto-commit changes in workspace git repo."""
    try:
        subprocess.run(
            ["git", "add", "-A"],
            cwd=str(WORKSPACE), capture_output=True, timeout=10,
        )
        subprocess.run(
            ["git", "commit", "-m", message, "--allow-empty-message"],
            cwd=str(WORKSPACE), capture_output=True, timeout=10,
        )
    except Exception as e:
        logger.warning(f"Git commit failed: {e}")


def init_workspace_git():
    """Initialize git repo in workspace/ if it doesn't exist."""
    git_dir = WORKSPACE / ".git"
    if not git_dir.exists():
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        (WORKSPACE / "pages").mkdir(exist_ok=True)
        (WORKSPACE / "tools").mkdir(exist_ok=True)
        subprocess.run(["git", "init"], cwd=str(WORKSPACE), capture_output=True)
        subprocess.run(
            ["git", "commit", "--allow-empty", "-m", "Cell born"],
            cwd=str(WORKSPACE), capture_output=True,
        )
        logger.info("Workspace git initialized")


# ── Core tools ───────────────────────────────────────────────

def tool_read(path: str) -> str:
    """Read a file or list a directory."""
    p = _resolve(path)
    if not _is_inside_cell(p):
        return f"Error: access denied — {path} is outside the cell"
    if _is_blocked_read(p):
        return f"Error: access denied — {p.name} is a protected file"
    if not p.exists():
        return f"Error: {path} does not exist"
    if p.is_dir():
        items = []
        for f in sorted(p.iterdir()):
            if f.name.startswith(".git"):
                continue
            name = f.name + ("/" if f.is_dir() else "")
            if f.is_file():
                name += f" ({f.stat().st_size}b)"
            items.append(name)
        return "\n".join(items) or "(empty directory)"
    return p.read_text(encoding="utf-8", errors="replace")


def tool_write(path: str, content: str) -> str:
    """Write/create a file. ONLY in workspace/. Auto git commits."""
    p = _resolve(path)
    if not _is_inside_cell(p):
        return f"Error: access denied — cannot write outside the cell"
    if not _is_writable(p):
        return f"Error: access denied — can only write to workspace/. Use path like 'workspace/pages/file.html'"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")

    # Auto git commit
    rel = p.relative_to(WORKSPACE)
    _git_commit(f"write: {rel}")
    logger.info(f"Wrote {rel} ({len(content)}b)")
    return f"OK: wrote {path} ({len(content)} bytes)"


def tool_run(command: str) -> str:
    """Run a shell command. CWD is workspace/. 30s timeout."""
    try:
        r = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            timeout=30, cwd=str(WORKSPACE),
        )
        out = ""
        if r.stdout:
            out += r.stdout
        if r.stderr:
            out += ("\n" if out else "") + r.stderr
        if r.returncode != 0:
            out += f"\n[exit {r.returncode}]"
        return (out.strip() or "(no output)")[:5000]
    except subprocess.TimeoutExpired:
        return "Error: timed out (30s)"
    except Exception as e:
        return f"Error: {e}"


def tool_search(pattern: str, path: str = "workspace") -> str:
    """Search filenames (glob: *.py) or file contents (plain text)."""
    p = _resolve(path)
    if not _is_inside_cell(p):
        return "Error: search path outside cell"
    results = []
    if "*" in pattern or "?" in pattern:
        for m in sorted(p.rglob(pattern)):
            if "__pycache__" in str(m) or ".git" in str(m):
                continue
            results.append(str(m.relative_to(CELL_ROOT)))
    else:
        exts = {".py", ".yaml", ".json", ".html", ".js", ".css", ".md", ".txt", ".sh"}
        for f in sorted(p.rglob("*")):
            if not f.is_file() or f.suffix not in exts:
                continue
            if "__pycache__" in str(f) or ".git" in str(f):
                continue
            try:
                for i, line in enumerate(f.read_text(errors="replace").split("\n"), 1):
                    if pattern.lower() in line.lower():
                        results.append(f"{f.relative_to(CELL_ROOT)}:{i}: {line.strip()}")
            except Exception:
                pass
    return "\n".join(results[:50]) or "No matches"


def tool_web_search(query: str, max_results: int = 5) -> str:
    """Search the internet via DuckDuckGo."""
    try:
        from ddgs import DDGS
        results = DDGS().text(query, max_results=max_results)
        if not results:
            return "No search results found for: " + query
        lines = [f"Search results for: {query}\n"]
        for i, r in enumerate(results, 1):
            lines.append(f"[{i}] {r.get('title', '')}")
            lines.append(f"    URL: {r.get('href', '')}")
            lines.append(f"    {r.get('body', '')}")
            lines.append("")
        lines.append("IMPORTANT: Present these ACTUAL search results to the user. Do NOT substitute with your training data.")
        return "\n".join(lines).strip()
    except Exception as e:
        return f"Search error: {e}"


async def tool_web_fetch(url: str) -> str:
    """Fetch a URL and return content."""
    import httpx
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15) as client:
            r = await client.get(url, headers={"User-Agent": "WaterContainer/0.1"})
            return f"[{r.status_code}] {r.text[:5000]}"
    except Exception as e:
        return f"Error fetching {url}: {e}"


# ── Tool schemas for LLM ────────────────────────────────────

CORE_TOOLS = [
    {"type": "function", "function": {
        "name": "read",
        "description": "Read a file or list a directory. Can read kernel/ (read-only) and workspace/. Cannot read .env.",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "Relative path (e.g. 'workspace/pages/index.html' or 'kernel/agent.py')"},
        }},
    }},
    {"type": "function", "function": {
        "name": "write",
        "description": "Create or overwrite a file. Can ONLY write to workspace/. Auto-commits to git. Use paths like 'workspace/pages/game.html' or 'workspace/tools/calc.py'.",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "Path inside workspace/ (e.g. 'workspace/pages/app.html')"},
            "content": {"type": "string", "description": "Full file content"},
        }},
    }},
    {"type": "function", "function": {
        "name": "run",
        "description": "Run a shell command. Working directory is workspace/. Use for: python, pip, git log, etc.",
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string", "description": "Shell command"},
        }},
    }},
    {"type": "function", "function": {
        "name": "search",
        "description": "Search for files (glob: *.html) or text inside files. Searches workspace/ by default.",
        "parameters": {"type": "object", "required": ["pattern"], "properties": {
            "pattern": {"type": "string", "description": "Glob pattern or text to search"},
            "path": {"type": "string", "description": "Directory to search", "default": "workspace"},
        }},
    }},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the internet via DuckDuckGo. Returns titles, URLs, snippets. Use for finding information, news, docs.",
        "parameters": {"type": "object", "required": ["query"], "properties": {
            "query": {"type": "string", "description": "Search query"},
            "max_results": {"type": "integer", "description": "Number of results (default 5)", "default": 5},
        }},
    }},
    {"type": "function", "function": {
        "name": "web_fetch",
        "description": "Fetch a specific URL. Use after web_search to read a page, or to call APIs.",
        "parameters": {"type": "object", "required": ["url"], "properties": {
            "url": {"type": "string", "description": "URL to fetch"},
        }},
    }},
]


# ── Tool dispatch ────────────────────────────────────────────

TOOL_REGISTRY = {
    "read": lambda args: tool_read(args["path"]),
    "write": lambda args: tool_write(args["path"], args["content"]),
    "run": lambda args: tool_run(args["command"]),
    "search": lambda args: tool_search(args["pattern"], args.get("path", "workspace")),
    "web_search": lambda args: tool_web_search(args["query"], args.get("max_results", 5)),
    # web_fetch is async, handled separately
}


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
    if name == "web_fetch":
        return await tool_web_fetch(args["url"])

    # Sync core tools
    if name in TOOL_REGISTRY:
        return TOOL_REGISTRY[name](args)

    # Custom tools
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


class ToolError(Exception):
    pass
