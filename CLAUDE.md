# Water Container — A Living Cell

## What This Is

Water Container is a self-modifying, LLM-powered environment that lives inside a container. It starts as "water" — shapeless — and becomes whatever you tell it to be. It can build web pages, create tools, run code, search the internet, and modify itself.

Think of it as **Claude Code as a deployed service** — an agent with tools (read, write, run, search, web) that can also create NEW tools at runtime. You talk to it through a CMD-style terminal in the browser.

The biological cell metaphor: DNA (cell.yaml), nucleus (LLM), cytoplasm (workspace), membrane (container boundary).

## Architecture (v2 — Clean Rebuild)

```
cellthing/
├── cell.yaml              ← Identity: name, version, purpose, LLM config
├── kernel/                ← THE ENGINE (4 files, ~550 lines total)
│   ├── agent.py           ← The one loop: message → LLM + tools → response
│   ├── tools.py           ← 5 core tools: read, write, run, search, web
│   ├── memory.py          ← SQLite: conversations, tool log, key-value state
│   └── server.py          ← FastAPI: terminal UI, /chat, /p/* page serving
├── workspace/             ← The cell's sandbox (everything it creates)
│   ├── pages/             ← HTML/JS/CSS served at /p/<filename>
│   └── tools/             ← Custom tools: .json (schema) + .py (handler)
├── db/                    ← SQLite (gitignored, runtime)
├── .env                   ← OPENROUTER_API_KEY (gitignored)
└── .git/
```

## Tech Stack (Minimal, zero LLM frameworks)

- **Python 3.12**, **FastAPI + Uvicorn**, **httpx** (raw LLM calls), **SQLite**, **pyyaml**, **python-dotenv**
- LLM: OpenRouter → Google Gemini 3 Flash Preview (raw HTTP, no SDK)
- **5 total dependencies**

## The One Loop (kernel/agent.py)

```
message → system prompt + history + tools
        → POST to OpenRouter (raw httpx)
        → tool_calls? → execute → append results → loop
        → text response? → save to memory → return
```

## Core Tools (immutable)

| Tool | What it does |
|---|---|
| `read(path)` | Read file or list directory |
| `write(path, content)` | Create/overwrite file |
| `run(command)` | Shell command (30s timeout) |
| `search(pattern)` | Glob or content search |
| `web(url)` | Fetch URL from internet |

## Custom Tools

Cell creates tools by writing `workspace/tools/<name>.json` + `.py`. Auto-loaded, available to LLM.

## How to Run

```bash
uvicorn kernel.server:app --reload --port 8000
```

## Known Issues / TODO

- **Isolation**: Cell can write to kernel/ — in Docker, kernel must be read-only volume
- **Web search**: `web` tool only fetches URLs, needs proper search API
- **Streaming**: Responses arrive all at once, should stream
- **Error handling**: Server 500s show as raw JSON errors in UI

## History

- **v1**: Self-healing webhook. 26 files. Proved concept (LLM healed broken transform via git branches). Too rigid.
- **v2 (current)**: Ground-up rebuild. 4 kernel files. One agent loop. General purpose. Cell builds its own tools and pages.
