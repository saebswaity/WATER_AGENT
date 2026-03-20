# Water Container — A Living Cell

## What This Is

Water Container is a self-modifying, LLM-powered environment that lives inside a container. It starts as "water" — shapeless — and becomes whatever you tell it to be. It can build web pages, create tools, run code, search the internet, modify its own UI, and run its own backend server.

Think of it as **Claude Code as a deployed service** — an agent with tools that can also create NEW tools at runtime, modify its own face, and build custom APIs.

The biological cell metaphor: DNA (cell.yaml), nucleus (LLM), cytoplasm (workspace), membrane (container boundary).

## Architecture (v0.2 — Three-Layer Cell)

```
cellthing/
├── cell.yaml              ← Identity: name, version, purpose, LLM config
├── kernel/                ← THE ENGINE (4 files, immutable, NEVER grows)
│   ├── server.py          ← 7 endpoints: /, /chat, /stream, /upload, /p/*, /conversations, /x/*
│   ├── agent.py           ← The one loop + SSE streaming variant
│   ├── tools.py           ← 6 core tools: read, write, run, search, web_search, web_fetch
│   └── memory.py          ← SQLite: conversations, tool log, key-value state
├── workspace/             ← The cell's world (everything it creates)
│   ├── ui/                ← Chat interface (served at /)
│   ├── pages/             ← Static pages (served at /p/*)
│   ├── tools/             ← Custom LLM tools (.json + .py)
│   ├── sidecar/           ← Cell's own backend server (proxied at /x/*)
│   ├── uploads/           ← Files from browser (POST /upload)
│   └── data/              ← Anything else
├── db/                    ← SQLite (gitignored, runtime)
├── .env                   ← OPENROUTER_API_KEY (gitignored)
└── .git/
```

## Kernel Endpoints (7, FINAL — this list never grows)

| Endpoint | Purpose |
|----------|---------|
| `GET /` | Serve workspace/ui/index.html (fallback: bare safe mode) |
| `POST /chat` | Agent loop → JSON response |
| `GET /stream` | Agent loop → SSE streaming |
| `POST /upload` | Save file to workspace/uploads/ |
| `GET /p/*` | Static file serving from workspace/pages/ |
| `GET /conversations` | List conversations |
| `ANY /x/*` | Reverse proxy to cell sidecar (port 8001) |

## Tech Stack

- **Python 3.12**, **Node.js** (for React/Vite), **FastAPI + Uvicorn**, **httpx**, **SQLite**, **pyyaml**, **python-dotenv**, **python-multipart**
- LLM: OpenRouter → Google Gemini 3 Flash Preview (raw HTTP, no SDK)
- **7 total dependencies**

## The Three Layers

**Layer 1: Kernel** — immutable infrastructure. Routes, agent loop, core tools, memory.
**Layer 2: Sidecar** — cell-authored backend. The cell writes workspace/sidecar/main.py, kernel auto-starts it and proxies /x/* to port 8001.
**Layer 3: Workspace** — the cell's world. UI, pages, tools, uploads, data.

## Core Tools (immutable)

| Tool | What it does |
|---|---|
| `read(path)` | Read file or list directory |
| `write(path, content)` | Create/overwrite file (workspace/ only) |
| `run(command)` | Shell command (30s timeout) |
| `search(pattern)` | Glob or content search |
| `web_search(query)` | Search internet (DuckDuckGo) |
| `web_fetch(url)` | Fetch a specific URL |

## How to Run

```bash
# Local development
uvicorn kernel.server:app --reload --port 8000

# Docker (production)
docker compose up --build
```

## History

- **v1**: Self-healing webhook. 26 files. Proved concept. Too rigid.
- **v2**: Ground-up rebuild. 4 kernel files. One agent loop. General purpose.
- **v0.2 (current)**: Three-layer architecture. Cell controls its UI, can build its own backend (sidecar), file upload, SSE streaming. Kernel is permanently complete.
