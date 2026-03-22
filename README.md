# Water Container

A self-modifying, LLM-powered agent that lives inside a Docker container.
It starts as water — shapeless — and becomes whatever you tell it to be.

It builds web pages, creates tools, runs code, searches the internet, spawns sub-agents, modifies its own config, and tracks every change in git. Think of it as **Claude Code as a deployed service** — an agent with 26 tools that can create new tools at runtime.

## Quick Start

```bash
# 1. Clone
git clone <repo-url>
cd cellthing

# 2. Set your API key
echo "OPENROUTER_API_KEY=your-key-here" > .env

# 3. Run
docker compose up --build

# 4. Open http://localhost:8000
```

Get an API key from [OpenRouter](https://openrouter.ai/) (supports 200+ models).

### Without Docker

```bash
pip install -e .
pip install playwright && playwright install chromium
uvicorn kernel.server:app --reload --port 8000
```

## What Can It Do?

Talk to it. It figures out the rest.

| You say | It does |
|---------|---------|
| "Build me a 3D game with Three.js" | Creates HTML, gives you `/p/game.html` |
| "Search the web for Python 3.12 changes" | Searches via SearXNG/DuckDuckGo, fetches results |
| "Create a tool that converts CSV to JSON" | Writes `tools/csv2json.json` + `.py` — callable immediately |
| "Research quantum computing using 3 sub-agents" | Spawns 3 parallel agents, each with their own tools |
| "Start a lab called redesign, experiment freely" | Creates a git branch, safe to throw away or keep |

## Architecture

```
Browser ──→ Kernel (immutable, 4 files) ──→ Workspace (cell's world)
               │                                │
               ├── server.py  (routes, SSE)     ├── pages/    HTML apps
               ├── agent.py   (one loop)        ├── tools/    custom tools
               ├── tools/     (26 built-in)     ├── uploads/  user files
               └── memory.py  (SQLite)          ├── data/     memory, state
                                                └── .git/     everything tracked
```

**Layer 1: Kernel** — 4 Python files. Routes, agent loop, tools, memory. Immutable — never grows.

**Layer 2: Workspace** — Everything the cell creates. Pages, tools, data, uploads. Has its own git repo. Every write auto-commits. Checkpoint and rollback at any time.

**Layer 3: Cells** — Multiple agents share one workspace. Each has its own purpose, tools, and LLM config. Switch between them via UI tabs.

## The 26 Tools

Tools are classified as **pure** (read-only, run in parallel) or **impure** (mutate state, run sequentially).

### File Operations
| Tool | Pure | What it does |
|------|------|-------------|
| `read(path)` | yes | Read file or list directory |
| `write(path, content)` | no | Create/overwrite file, auto-commits |
| `edit(path, old, new)` | no | Find-and-replace in a file |
| `append(path, content)` | no | Append to end of file |
| `run(command)` | no | Shell command (30s timeout) |
| `search(pattern)` | yes | Glob or text search |
| `diff(path, path2)` | yes | Git diff or compare two files |
| `checkpoint(label)` | no | Git tag — save point before risky ops |
| `rollback(label)` | no | Restore workspace to a checkpoint |

### Web & Network
| Tool | Pure | What it does |
|------|------|-------------|
| `web_search(query)` | yes | Internet search (SearXNG / DuckDuckGo) |
| `web_fetch(url)` | yes | HTTP GET, text extraction |
| `browse(url)` | yes | Real browser via Playwright (renders JS) |
| `http_request(method, url, body)` | yes | Full HTTP client for APIs |
| `download(url, path)` | no | Save file to workspace |
| `render_html(source, output)` | yes | Render HTML to PNG/PDF |

### System
| Tool | Pure | What it does |
|------|------|-------------|
| `wait(seconds)` | yes | Sleep, max 300s |
| `notify(message)` | no | Browser notification |
| `healthcheck()` | yes | Self-diagnostics: disk, DB, API, git |
| `audit_log(last_n)` | yes | Query tool call history |
| `retry(tool, args, attempts)` | no | Retry with exponential backoff |

### Self-Modification
| Tool | What it does |
|------|-------------|
| `configure(cell_id, ...)` | Change LLM model, temperature, purpose, tools |
| `lab(action, name)` | Git branch isolation: start, merge, discard |
| `remember(topic, fact)` | Save to long-term memory |
| `recall(topic)` | Retrieve memories |
| `forget(topic)` | Delete memory |

### Sub-Agents
| Tool | What it does |
|------|-------------|
| `create_agent(task, tools, budget)` | Spawn isolated sub-agent. Multiple calls run **in parallel**. |

### Custom Tools

The cell creates new tools at runtime:

1. Write `tools/name.json` — OpenAI function schema
2. Write `tools/name.py` — handler (receives args on stdin, prints result)
3. Tool is callable **immediately** in the next turn

## Multi-Cell System

Three default cells ship in `cells/`:

| Cell | Purpose | Tools |
|------|---------|-------|
| **water** | Universal — becomes what you need | All 26 |
| **researcher** | Web research, analysis | web_search, web_fetch, browse, read, write |
| **builder** | Build pages and tools | read, write, edit, run, search |

Create new cells via `/cells` endpoint or `configure()` tool. Each cell gets its own conversation history. UI shows tabs to switch between them.

## Live Process Visibility (v0.5)

The chat streams the full agent process in real-time via SSE:

```
⠋ thinking...                              ← LLM generating response
⠋ preparing: edit, write                   ← tool names appear as LLM decides
  edit({"path":"pages/game.html",...})      ← args stream in live
── 2 tools (parallel) ──                   ← phase marker
⠋ web_search(query="three.js docs") 1.2s  ← spinner + elapsed time
✓ web_fetch(url="threejs.org")     0.8s   ← done
  threejs.org — Three.js docs...           ← result preview
┌─ sub-agent: research Python docs ───     ← nested sub-agent
│ ✓ web_search(query="python 3.12")       ← inner tool calls
│ Found 3 key changes...                   ← inner response
└──────────────────────────────────────
```

**SSE event types:** `thinking`, `action`, `tool_done`, `tool_result`, `phase`, `sub_agent_start`, `sub_agent_event`, `token`, `context`, `done`

## Three-Phase Tool Execution

When the LLM calls multiple tools in one turn:

1. **Phase 1 — Pure (pmap):** Read-only tools run concurrently with `asyncio.gather()`
2. **Phase 2 — Impure (map):** Mutating tools run sequentially, preserving order
3. **Phase 3 — Reassemble:** Results fed back to LLM in original call order

```python
# 3 web searches + 1 file write in one turn:
web_search("react")    ─┐
web_search("vue")      ─┤ Phase 1: all 3 run simultaneously
web_search("svelte")   ─┘
write("data/comparison.md", results)  ← Phase 2: runs after all searches complete
```

## Lab Mode

Safe experimentation using git branches:

```
lab('start', 'redesign')   → creates branch lab/redesign
# ... experiment freely, every change auto-commits ...
lab('merge', 'redesign')   → merge back to main (keep the work)
lab('discard', 'redesign') → delete branch (throw it away)
lab('list')                → show active labs
```

## Endpoints

| Endpoint | Purpose |
|----------|---------|
| `GET /` | Chat UI |
| `GET /stream` | SSE streaming (thinking + tools + response) |
| `POST /chat` | Agent loop, JSON response |
| `POST /upload` | Upload file to workspace |
| `GET /p/*` | Serve pages from workspace/pages/ |
| `GET /f/*` | Serve any workspace file |
| `GET /cells` | List cells |
| `POST /cells` | Create cell |

## The Cell Metaphor

| Biology | Water Container |
|---------|----------------|
| DNA | `cell.yaml` — identity, purpose, LLM config |
| Nucleus | LLM — the thinking engine |
| Cytoplasm | `workspace/` — where work happens |
| Membrane | Docker container — the boundary |
| Ribosomes | 26 tools — the cell's hands |
| Mitosis | `create_agent()` — spawn sub-cells |
| Memory | `data/memory/` — persists across conversations |
| Mutation | `configure()` — the cell modifies its own DNA |

## Tech Stack

- **Python 3.12**, **FastAPI + Uvicorn**, **httpx** (raw API, zero LLM frameworks)
- **SQLite** (conversations, tool log), **PyYAML** (cell configs)
- **Playwright** (browser tool), **SearXNG** (local search engine)
- **Vanilla JS** frontend (Marked.js, Prism.js, DOMPurify)
- **Docker** with security: non-root, capabilities dropped, no-new-privileges
- LLM: [OpenRouter](https://openrouter.ai/) -> default Gemini 3 Flash (1M context)
- **7 Python dependencies total**

## Project Structure

```
cellthing/
├── kernel/                ← The engine (immutable)
│   ├── server.py          ← Routes, SSE streaming
│   ├── agent.py           ← One loop + streaming + sub-agents
│   ├── tools/             ← 26 tools (core, web, system)
│   ├── memory.py          ← SQLite persistence
│   └── ui/                ← Chat interface (app.js, style.css)
├── cells/                 ← Cell configs (water, researcher, builder)
├── workspace/             ← Cell's world (git-tracked)
│   ├── pages/             ← HTML served at /p/*
│   ├── tools/             ← Custom tools (.json + .py)
│   ├── uploads/           ← User uploads
│   └── data/              ← Memory, state, anything
├── cell.yaml              ← Default cell identity
├── Dockerfile
├── docker-compose.yml
└── .env                   ← OPENROUTER_API_KEY (gitignored)
```

## Version History

| Version | What changed |
|---------|-------------|
| v0.1 | Self-healing webhook concept |
| v0.2 | Ground-up rebuild: 4-file kernel, one loop, streaming, SQLite |
| v0.3 | Multi-cell agents, sub-agents, file browser |
| v0.4 | 26 tools, modular architecture, SearXNG, Playwright, pure/impure execution |
| v0.5 | Live process visibility: thinking indicator, tool results, sub-agent streaming |

## License

MIT
