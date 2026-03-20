# Water Container

A self-modifying, LLM-powered environment that lives inside a Docker container.
It starts as water — shapeless — and becomes whatever you tell it to be.

Think of it as **Claude Code as a deployed service**. You talk to it through a terminal in the browser. It can build web pages, create tools, run code, search the internet, modify its own UI, and run its own backend server.

## Quick Start

```bash
# 1. Clone
git clone <repo-url>
cd cellthing

# 2. Set your API key
echo "OPENROUTER_API_KEY=your-key-here" > .env

# 3. Run with Docker
docker compose up --build

# 4. Open http://localhost:8000
```

Get an API key from [OpenRouter](https://openrouter.ai/) (supports 200+ models).

### Run without Docker (development)

```bash
pip install -e .
uvicorn kernel.server:app --reload --port 8000
```

## What Can It Do?

Talk to it naturally. It figures out the rest.

| You say | It does |
|---------|---------|
| "Build me a tic-tac-toe game" | Creates an HTML page, gives you the link |
| "Search the web for Python 3.12 changes" | Searches DuckDuckGo, shows results |
| "Create a tool that converts CSV to JSON" | Builds a custom tool it can use forever |
| "Change the chat background to dark blue" | Edits its own UI |
| "I need a file upload API with thumbnails" | Builds its own backend server |

## Architecture

```
                    Browser
                       |
            ┌──────────┴──────────┐
            │   KERNEL (immutable) │
            │                      │
  GET /  ───┤  Chat UI (from       │
 POST /chat ┤  workspace/ui/)      │
 GET /stream┤                      │
POST /upload┤  7 endpoints.        │
  GET /p/*  ┤  Never grows.        │
  ANY /x/*──┤──────────────────────┼───→ Cell's Sidecar (port 8001)
            └──────────────────────┘     (cell builds this itself)
                       |
              ┌────────┴────────┐
              │   WORKSPACE     │
              │                 │
              │  ui/      face  │
              │  pages/   apps  │
              │  tools/   brain │
              │  sidecar/ body  │
              │  uploads/ inbox │
              │  data/    memory│
              └─────────────────┘
```

### The Three Layers

**Layer 1: Kernel** — 4 Python files, immutable, never changes. Routes requests, runs the agent loop, executes tools, stores memory.

**Layer 2: Sidecar** — The cell's own backend server. It writes `workspace/sidecar/main.py`, the kernel auto-starts it and proxies `/x/*` to port 8001. Optional — only exists if the cell creates it.

**Layer 3: Workspace** — Everything the cell creates. UI, pages, tools, uploads, data. Has its own git repo tracking every change.

### Kernel Endpoints (7 total, final)

| Endpoint | Purpose |
|----------|---------|
| `GET /` | Serve the chat UI (from workspace, with safe-mode fallback) |
| `POST /chat` | Send a message, get a response (JSON) |
| `GET /stream` | Same, but with real-time SSE streaming |
| `POST /upload` | Upload a file to workspace/uploads/ |
| `GET /p/*` | Serve static files from workspace/pages/ |
| `GET /conversations` | List past conversations |
| `ANY /x/*` | Reverse proxy to cell's sidecar server |

### Core Tools (6, immutable)

| Tool | What it does |
|------|-------------|
| `read(path)` | Read a file or list a directory |
| `write(path, content)` | Create/edit files in workspace/ (auto git commits) |
| `run(command)` | Run shell commands (30s timeout) |
| `search(pattern)` | Find files or search text |
| `web_search(query)` | Search the internet via DuckDuckGo |
| `web_fetch(url)` | Fetch a specific URL |

The cell can also create **custom tools** by writing `.json` (schema) + `.py` (handler) in `workspace/tools/`.

## Docker Security

- Entire filesystem is **read-only** except workspace/ and db/ volumes
- Runs as **non-root** user `cell`
- All Linux capabilities **dropped**
- `no-new-privileges` enforced
- `.env` file blocked from cell access
- kernel/ directory is immutable — cell cannot modify the engine

## Tech Stack

- **Python 3.12** + **Node.js** (for React/Vite)
- **FastAPI** + **Uvicorn** (HTTP server)
- **httpx** (raw LLM API calls — zero LLM frameworks)
- **SQLite** (conversations, tool log, state)
- **DuckDuckGo** (web search, no API key needed)
- LLM: [OpenRouter](https://openrouter.ai/) → any model (default: Gemini 3 Flash)

## The Cell Metaphor

| Biology | Water Container |
|---------|----------------|
| DNA | `cell.yaml` — identity and config |
| Nucleus | LLM — the thinking engine |
| Cytoplasm | `workspace/` — where work happens |
| Membrane | Docker container — the boundary |
| Ribosomes | Tools — read, write, run, search, web |
| Endoplasmic reticulum | Sidecar — the cell's custom backend |

## Project Structure

```
cellthing/
├── kernel/          ← The engine (read-only, immutable)
│   ├── server.py    ← HTTP routes (7 endpoints)
│   ├── agent.py     ← The agent loop + streaming
│   ├── tools.py     ← 6 core tools + custom tool loader
│   └── memory.py    ← SQLite persistence
├── workspace/       ← The cell's world (writable)
│   ├── ui/          ← Chat interface
│   ├── pages/       ← Static pages
│   ├── tools/       ← Custom LLM tools
│   ├── sidecar/     ← Cell's backend server
│   ├── uploads/     ← Uploaded files
│   └── data/        ← Anything else
├── cell.yaml        ← Cell identity
├── Dockerfile
├── docker-compose.yml
└── .env             ← API key (gitignored)
```

## License

MIT
