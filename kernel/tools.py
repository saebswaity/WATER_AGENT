"""Core tools — the cell's hands. These 6 tools can never be deleted.

read       — read files or list directories
write      — create or edit files
run        — execute shell commands
search     — find files or content
web_search — search the internet (DuckDuckGo, no API key)
web_fetch  — fetch a specific URL
"""

import json
import subprocess
import sys
from pathlib import Path

CELL_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE = CELL_ROOT / "workspace"


def _safe_path(path: str) -> Path:
    """Resolve path, ensure it stays inside the cell."""
    resolved = (CELL_ROOT / path).resolve()
    cell_resolved = CELL_ROOT.resolve()
    if not str(resolved).startswith(str(cell_resolved)):
        raise ToolError(f"Access denied: {path} is outside the cell")
    return resolved


# ── Core tools ───────────────────────────────────────────────

def tool_read(path: str) -> str:
    """Read a file or list a directory."""
    p = _safe_path(path)
    if not p.exists():
        return f"Error: {path} does not exist"
    if p.is_dir():
        items = []
        for f in sorted(p.iterdir()):
            name = f.name + ("/" if f.is_dir() else "")
            if f.is_file():
                size = f.stat().st_size
                name += f" ({size}b)"
            items.append(name)
        return "\n".join(items) or "(empty directory)"
    return p.read_text(encoding="utf-8", errors="replace")


def tool_write(path: str, content: str) -> str:
    """Write or create a file. Creates parent dirs automatically."""
    p = _safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"OK: wrote {path} ({len(content)} bytes)"


def tool_run(command: str) -> str:
    """Run a shell command. 30s timeout."""
    try:
        r = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            timeout=30, cwd=str(CELL_ROOT),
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
    p = _safe_path(path)
    results = []
    if "*" in pattern or "?" in pattern:
        for m in sorted(p.rglob(pattern)):
            if "__pycache__" in str(m):
                continue
            results.append(str(m.relative_to(CELL_ROOT)))
    else:
        exts = {".py", ".yaml", ".json", ".html", ".js", ".css", ".md", ".txt", ".sh"}
        for f in sorted(p.rglob("*")):
            if not f.is_file() or f.suffix not in exts or "__pycache__" in str(f):
                continue
            try:
                for i, line in enumerate(f.read_text(errors="replace").split("\n"), 1):
                    if pattern.lower() in line.lower():
                        results.append(f"{f.relative_to(CELL_ROOT)}:{i}: {line.strip()}")
            except Exception:
                pass
    return "\n".join(results[:50]) or "No matches"


def tool_web_search(query: str, max_results: int = 5) -> str:
    """Search the internet using DuckDuckGo. Returns titles, URLs, and snippets."""
    try:
        from ddgs import DDGS
        results = DDGS().text(query, max_results=max_results)
        if not results:
            return "No search results found for: " + query
        lines = [f"Search results for: {query}\n"]
        for i, r in enumerate(results, 1):
            title = r.get("title", "No title")
            url = r.get("href", "")
            body = r.get("body", "")
            lines.append(f"[{i}] {title}")
            lines.append(f"    URL: {url}")
            lines.append(f"    {body}")
            lines.append("")
        lines.append("IMPORTANT: Present these ACTUAL search results to the user. Do NOT substitute with your training data.")
        return "\n".join(lines).strip()
    except Exception as e:
        return f"Search error: {e}"


async def tool_web_fetch(url: str) -> str:
    """Fetch a URL and return its content (text/html, truncated to 5000 chars)."""
    import httpx
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15) as client:
            r = await client.get(url, headers={"User-Agent": "WaterContainer/0.1"})
            content = r.text[:5000]
            return f"[{r.status_code}] {content}"
    except Exception as e:
        return f"Error fetching {url}: {e}"


# ── Tool schemas for LLM ────────────────────────────────────

CORE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read",
            "description": "Read a file or list a directory. Use relative paths from cell root.",
            "parameters": {
                "type": "object", "required": ["path"],
                "properties": {"path": {"type": "string", "description": "Relative file/dir path"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write",
            "description": "Create or overwrite a file. Creates parent directories. Use this to build HTML pages, scripts, tools, configs, anything.",
            "parameters": {
                "type": "object", "required": ["path", "content"],
                "properties": {
                    "path": {"type": "string", "description": "Relative file path to write"},
                    "content": {"type": "string", "description": "Full file content"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run",
            "description": "Execute a shell command in the cell. Use for: running scripts, pip install, git, python, etc.",
            "parameters": {
                "type": "object", "required": ["command"],
                "properties": {"command": {"type": "string", "description": "Shell command"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": "Search for files (glob: *.html, *.py) or search text inside files.",
            "parameters": {
                "type": "object", "required": ["pattern"],
                "properties": {
                    "pattern": {"type": "string", "description": "Glob pattern or text to search"},
                    "path": {"type": "string", "description": "Directory to search in", "default": "."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the internet using DuckDuckGo. Returns titles, URLs, and snippets. Use this to find information, news, docs, tutorials.",
            "parameters": {
                "type": "object", "required": ["query"],
                "properties": {
                    "query": {"type": "string", "description": "Search query"},
                    "max_results": {"type": "integer", "description": "Number of results (default 5)", "default": 5},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch a specific URL and return its content. Use after web_search to read a specific page, or to call APIs.",
            "parameters": {
                "type": "object", "required": ["url"],
                "properties": {"url": {"type": "string", "description": "URL to fetch"}},
            },
        },
    },
]


def get_custom_tools() -> list[dict]:
    """Load custom tool schemas from workspace/tools/*.json, normalize to OpenAI format."""
    tools_dir = WORKSPACE / "tools"
    if not tools_dir.exists():
        return []
    schemas = []
    for f in sorted(tools_dir.glob("*.json")):
        try:
            raw = json.loads(f.read_text())
            # Normalize: if the LLM wrote a flat schema, wrap it
            if "type" in raw and raw.get("type") == "function" and "function" in raw:
                schemas.append(raw)  # already OpenAI format
            elif "name" in raw:
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": raw["name"],
                        "description": raw.get("description", ""),
                        "parameters": raw.get("parameters", {"type": "object", "properties": {}}),
                    },
                })
        except Exception:
            pass
    return schemas


def get_all_tools() -> list[dict]:
    """All tool schemas: core + custom."""
    return CORE_TOOLS + get_custom_tools()


async def execute(name: str, args: dict) -> str:
    """Execute a tool by name."""
    if name == "read":
        return tool_read(args["path"])
    elif name == "write":
        return tool_write(args["path"], args["content"])
    elif name == "run":
        return tool_run(args["command"])
    elif name == "search":
        return tool_search(args["pattern"], args.get("path", "."))
    elif name == "web_search":
        return tool_web_search(args["query"], args.get("max_results", 5))
    elif name == "web_fetch":
        return await tool_web_fetch(args["url"])
    elif name == "web":
        # Force redirect ALL "web" calls to web_search
        # The LLM keeps hallucinating this tool — always treat as search
        url = args.get("url", "")
        query = args.get("query", "")
        if url:
            from urllib.parse import urlparse, parse_qs
            parsed = parse_qs(urlparse(url).query)
            query = parsed.get("q", [""])[0] or url
        return tool_web_search(query, 5) if query else "Error: use web_search(query='...') instead"
    else:
        return _run_custom(name, args)


def _run_custom(name: str, args: dict) -> str:
    """Run a custom tool by name."""
    handler = WORKSPACE / "tools" / f"{name}.py"
    if not handler.exists():
        return f"Error: unknown tool '{name}'"
    try:
        r = subprocess.run(
            [sys.executable, str(handler)],
            input=json.dumps(args), capture_output=True, text=True,
            timeout=30, cwd=str(CELL_ROOT),
        )
        if r.returncode != 0:
            return f"Error: {r.stderr[:500]}"
        return r.stdout.strip()[:5000]
    except Exception as e:
        return f"Error: {e}"


class ToolError(Exception):
    pass
