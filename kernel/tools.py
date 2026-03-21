"""Core tools — the cell's hands. 8 immutable tools.

Cell root = workspace/. The cell cannot see or access anything outside workspace/.
All paths are relative to workspace/ (e.g. "pages/game.html" not "workspace/pages/game.html").

read       — read files or list directories
write      — create/overwrite files (auto git commit)
edit       — find-and-replace in a file (auto git commit)
append     — add to end of a file (auto git commit)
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

# PROJECT_ROOT is where kernel/ lives — cell CANNOT access this
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# WORKSPACE is the cell's entire world — all paths resolve relative to this
WORKSPACE = PROJECT_ROOT / "workspace"


def _resolve(path: str) -> Path:
    """Resolve a relative path against WORKSPACE (the cell's root)."""
    # Strip leading workspace/ if the LLM includes it (backward compat)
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


def init_workspace_git():
    """Initialize git repo in workspace/ if it doesn't exist."""
    git_dir = WORKSPACE / ".git"
    if not git_dir.exists():
        WORKSPACE.mkdir(parents=True, exist_ok=True)
        for d in ("pages", "tools", "sidecar", "uploads", "data"):
            (WORKSPACE / d).mkdir(exist_ok=True)
        subprocess.run(["git", "init"], cwd=str(WORKSPACE), capture_output=True)
        subprocess.run(["git", "commit", "--allow-empty", "-m", "Cell born"],
                       cwd=str(WORKSPACE), capture_output=True)
        logger.info("Workspace git initialized")


# ── Core tools ───────────────────────────────────────────────

def tool_read(path: str) -> str:
    """Read a file or list a directory. Cell can ONLY read inside workspace/."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return f"Error: access denied — cannot read outside workspace"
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
    """Write/create a file inside workspace/. Auto git commits."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot write outside workspace"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")

    rel = p.relative_to(WORKSPACE)
    _git_commit(f"write: {rel}")
    logger.info(f"Wrote {rel} ({len(content)}b)")
    return f"OK: wrote {rel} ({len(content)} bytes)"


def tool_edit(path: str, old_string: str, new_string: str) -> str:
    """Find and replace a specific string in a file inside workspace/. Auto git commits."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot edit outside workspace"
    if not p.exists():
        return f"Error: {path} does not exist"
    if not p.is_file():
        return f"Error: {path} is not a file"

    content = p.read_text(encoding="utf-8", errors="replace")
    count = content.count(old_string)
    if count == 0:
        return f"Error: old_string not found in {path}. Read the file first to get the exact text."
    if count > 1:
        return f"Error: old_string found {count} times in {path}. Provide more context to make it unique."

    new_content = content.replace(old_string, new_string, 1)
    p.write_text(new_content, encoding="utf-8")

    rel = p.relative_to(WORKSPACE)
    _git_commit(f"edit: {rel}")
    logger.info(f"Edited {rel}")
    return f"OK: edited {rel} (replaced {len(old_string)} chars with {len(new_string)} chars)"


def tool_append(path: str, content: str) -> str:
    """Append content to end of a file inside workspace/. Auto git commits."""
    p = _resolve(path)
    if not _is_inside_workspace(p):
        return "Error: access denied — cannot append outside workspace"
    p.parent.mkdir(parents=True, exist_ok=True)

    with open(p, "a", encoding="utf-8") as f:
        f.write(content)

    rel = p.relative_to(WORKSPACE)
    _git_commit(f"append: {rel}")
    logger.info(f"Appended to {rel} ({len(content)}b)")
    return f"OK: appended {len(content)} bytes to {rel}"


MEMORY_DIR = WORKSPACE / "data" / "memory"


def tool_remember(topic: str, fact: str) -> str:
    """Save a fact to long-term memory under a topic. Memories persist across conversations."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    safe_topic = topic.strip().lower().replace(" ", "_").replace("/", "_")
    if not safe_topic:
        return "Error: topic cannot be empty"
    path = MEMORY_DIR / f"{safe_topic}.md"

    import datetime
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
    """Recall memories. If topic is given, read that topic. If empty, list all memory topics."""
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    if not topic.strip():
        # List all memory files
        files = sorted(MEMORY_DIR.glob("*.md"))
        if not files:
            return "No memories saved yet. Use remember(topic, fact) to save something."
        lines = ["Saved memory topics:"]
        for f in files:
            name = f.stem
            size = f.stat().st_size
            line_count = len(f.read_text(errors="replace").strip().split("\n"))
            lines.append(f"  - {name} ({line_count} entries, {size}b)")
        return "\n".join(lines)

    # Read specific topic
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


def tool_search(pattern: str, path: str = ".") -> str:
    """Search filenames (glob: *.py) or file contents (plain text)."""
    # Strip workspace/ prefix for backward compat
    clean = path.strip()
    if clean.startswith("workspace"):
        clean = clean.replace("workspace", ".", 1)
    p = _resolve(clean)
    if not _is_inside_workspace(p):
        return "Error: search path outside workspace"
    results = []
    if "*" in pattern or "?" in pattern:
        for m in sorted(p.rglob(pattern)):
            if "__pycache__" in str(m) or ".git" in str(m):
                continue
            results.append(str(m.relative_to(WORKSPACE)))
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
                        results.append(f"{f.relative_to(WORKSPACE)}:{i}: {line.strip()}")
            except Exception:
                pass
    return "\n".join(results[:50]) or "No matches"


def tool_web_search(query: str, max_results: int = 5) -> str:
    """Search the internet. Tries Tavily first (if key set), falls back to DuckDuckGo."""
    import datetime
    import os

    today = datetime.date.today().isoformat()
    year = datetime.date.today().year
    date_hint = f" (as of {today})"

    # Try Tavily first (best quality, built for LLM agents)
    tavily_key = os.environ.get("TAVILY_API_KEY", "")
    if tavily_key:
        try:
            from tavily import TavilyClient
            client = TavilyClient(api_key=tavily_key)
            response = client.search(
                query=query,
                search_depth="basic",
                max_results=max_results,
                include_answer=True,
                time_range="month",
            )
            lines = [f"Search results for: {query}{date_hint}\n"]
            if response.get("answer"):
                lines.append(f"AI Summary: {response['answer']}\n")
            for i, r in enumerate(response.get("results", []), 1):
                lines.append(f"[{i}] {r.get('title', '')}")
                lines.append(f"    URL: {r.get('url', '')}")
                lines.append(f"    {r.get('content', '')}")
                lines.append("")
            lines.append("IMPORTANT: Present these ACTUAL search results. Do NOT substitute with training data.")
            return "\n".join(lines).strip()
        except Exception as e:
            logger.warning(f"Tavily failed: {e}, falling back to DuckDuckGo")

    # Fallback: DuckDuckGo with date-augmented query
    try:
        from ddgs import DDGS
        # Add year to bias toward recent results
        augmented = f"{query} {year}"
        results = DDGS().text(augmented, max_results=max_results)
        if not results:
            results = DDGS().text(query, max_results=max_results)
        if not results:
            return "No search results found for: " + query

        lines = [f"Search results for: {query}{date_hint}\n"]
        for i, r in enumerate(results, 1):
            lines.append(f"[{i}] {r.get('title', '')}")
            lines.append(f"    URL: {r.get('href', '')}")
            lines.append(f"    {r.get('body', '')}")
            lines.append("")
        lines.append("IMPORTANT: Present these ACTUAL search results. Do NOT substitute with training data.")
        lines.append("TIP: For breaking news, use web_fetch on the top URL to get full details.")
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


# ── Sub-agent tool ────────────────────────────────────────────

async def tool_create_agent(task: str, tools_list: list[str] | None = None, budget: int = 10, cell_id: str = "sub") -> str:
    """Spawn a sub-agent to do a task. It runs, does the work, returns the result. Like a function call."""
    from kernel import agent

    # Build a temporary cell config for the sub-agent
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
        # Run the sub-agent with the task as its message
        # Use a fresh conversation, limited tool calls via budget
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


# ── Tool schemas for LLM ────────────────────────────────────

CORE_TOOLS = [
    {"type": "function", "function": {
        "name": "read",
        "description": "Read a file or list a directory. Paths are relative to your workspace root (e.g. 'pages/game.html', 'tools/', '.').",
        "parameters": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "Relative path (e.g. 'pages/index.html', 'tools/calc.py', '.')"},
        }},
    }},
    {"type": "function", "function": {
        "name": "write",
        "description": "Create or overwrite a file. Auto-commits to git. Paths relative to workspace root (e.g. 'pages/game.html').",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "Path (e.g. 'pages/app.html', 'tools/calc.py')"},
            "content": {"type": "string", "description": "Full file content"},
        }},
    }},
    {"type": "function", "function": {
        "name": "edit",
        "description": "Edit a file by finding and replacing a specific string. MUCH better than write() for modifying existing files. The old_string must appear exactly ONCE. Read the file first to get exact text.",
        "parameters": {"type": "object", "required": ["path", "old_string", "new_string"], "properties": {
            "path": {"type": "string", "description": "Path to file (e.g. 'pages/game.html')"},
            "old_string": {"type": "string", "description": "Exact text to find (must be unique in the file)"},
            "new_string": {"type": "string", "description": "Replacement text"},
        }},
    }},
    {"type": "function", "function": {
        "name": "append",
        "description": "Append content to the end of a file. Creates the file if it doesn't exist.",
        "parameters": {"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "Path to file (e.g. 'data/log.txt')"},
            "content": {"type": "string", "description": "Content to append"},
        }},
    }},
    {"type": "function", "function": {
        "name": "run",
        "description": "Run a shell command. Working directory is your workspace root. Use for: python, pip, node, npm, git, etc.",
        "parameters": {"type": "object", "required": ["command"], "properties": {
            "command": {"type": "string", "description": "Shell command"},
        }},
    }},
    {"type": "function", "function": {
        "name": "search",
        "description": "Search for files (glob: *.html) or text inside files. Searches entire workspace by default.",
        "parameters": {"type": "object", "required": ["pattern"], "properties": {
            "pattern": {"type": "string", "description": "Glob pattern or text to search"},
            "path": {"type": "string", "description": "Directory to search (default: root)", "default": "."},
        }},
    }},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the internet. Returns titles, URLs, snippets. For current events or breaking news, ALWAYS follow up with web_fetch on the top result URL to get full, up-to-date details.",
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
    {"type": "function", "function": {
        "name": "remember",
        "description": "Save a fact to long-term memory. Memories persist across conversations. Use for: user preferences, project context, important facts, things the user tells you to remember.",
        "parameters": {"type": "object", "required": ["topic", "fact"], "properties": {
            "topic": {"type": "string", "description": "Memory category (e.g. 'user', 'preferences', 'project', 'notes')"},
            "fact": {"type": "string", "description": "The fact to remember"},
        }},
    }},
    {"type": "function", "function": {
        "name": "recall",
        "description": "Recall memories. Pass a topic to read that memory file, or pass empty string to list all saved topics.",
        "parameters": {"type": "object", "required": [], "properties": {
            "topic": {"type": "string", "description": "Topic to recall (empty = list all topics)", "default": ""},
        }},
    }},
    {"type": "function", "function": {
        "name": "forget",
        "description": "Delete all memories for a topic.",
        "parameters": {"type": "object", "required": ["topic"], "properties": {
            "topic": {"type": "string", "description": "Topic to forget"},
        }},
    }},
    {"type": "function", "function": {
        "name": "create_agent",
        "description": "Spawn a sub-agent to do a task in parallel. The sub-agent runs, does the work using its tools, and returns the result. Like a function call but the function is an LLM. Use for: research tasks, building pages, any work you want to delegate.",
        "parameters": {"type": "object", "required": ["task"], "properties": {
            "task": {"type": "string", "description": "What the sub-agent should do (be specific and clear)"},
            "tools": {"type": "array", "items": {"type": "string"}, "description": "Tools the sub-agent can use (default: read, write, search, web_search, web_fetch)", "default": ["read", "write", "search", "web_search", "web_fetch"]},
            "budget": {"type": "integer", "description": "Max tool calls the sub-agent can make (default: 10)", "default": 10},
        }},
    }},
]


# ── Tool dispatch ────────────────────────────────────────────

TOOL_REGISTRY = {
    "read": lambda args: tool_read(args["path"]),
    "write": lambda args: tool_write(args["path"], args["content"]),
    "edit": lambda args: tool_edit(args["path"], args["old_string"], args["new_string"]),
    "append": lambda args: tool_append(args["path"], args["content"]),
    "run": lambda args: tool_run(args["command"]),
    "search": lambda args: tool_search(args["pattern"], args.get("path", ".")),
    "web_search": lambda args: tool_web_search(args["query"], args.get("max_results", 5)),
    "remember": lambda args: tool_remember(args["topic"], args["fact"]),
    "recall": lambda args: tool_recall(args.get("topic", "")),
    "forget": lambda args: tool_forget(args["topic"]),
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
    if name == "create_agent":
        return await tool_create_agent(args["task"], args.get("tools"), args.get("budget", 10))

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
