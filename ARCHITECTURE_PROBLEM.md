# Water Container — Architecture Problem: The Self-Modifying UI

## Context

We're building a "Water Container" — a self-modifying, LLM-powered environment that lives in a Docker container. Think of it as Claude Code but deployed as a web service. The user talks to it through a browser, and it can build anything inside its container.

**The cell has 6 core tools:** read, write, run, search, web_search, web_fetch.

**It has already proven it can:**
- Build HTML pages (tic-tac-toe game, counter app)
- Create custom tools (calculator)
- Search the internet (DuckDuckGo)
- Auto-git-commit every change it makes

**Docker isolation:**
- `kernel/` is READ-ONLY (4 files: agent.py, tools.py, memory.py, server.py)
- `workspace/` is WRITABLE (pages, tools, files — everything cell creates)
- Cell cannot read .env, cannot write to kernel/

## The Architecture

```
kernel/server.py (READ-ONLY):
  GET  /        → serves hardcoded HTML (the chat terminal UI)
  POST /chat    → the agent loop (LLM + tools)
  GET  /p/*     → serves files from workspace/pages/

kernel/agent.py (READ-ONLY):
  message → LLM + tools → response (the one loop)

kernel/tools.py (READ-ONLY):
  6 core tools: read, write, run, search, web_search, web_fetch

workspace/ (WRITABLE):
  pages/    → HTML files served at /p/*
  tools/    → custom tools (.json schema + .py handler)
```

## The Problem

The cell can build pages at `/p/*`, but the MAIN interface at `/` is hardcoded HTML inside `kernel/server.py`. This creates several limitations:

### Problem 1: The cell can't modify its own interface

```
User: "Change the chat background to dark blue"
Cell: I can't. The chat UI is in kernel/server.py which is read-only.
```

The cell can build NEW pages but can't modify the ONE page it lives in.

### Problem 2: The cell can't add capabilities to its interface

```
User: "Add a file upload button to the chat"
Cell: I can't. That would require:
  1. Modifying the chat HTML (read-only in kernel)
  2. Adding a POST /upload endpoint (read-only in kernel)
```

### Problem 3: What if the cell builds a SECOND chat page?

```
User: "Build me a chat page with file upload"
Cell: *creates workspace/pages/chat2.html*
  - This page has a text input + file upload button
  - The text input calls POST /chat (works! kernel endpoint exists)
  - The file upload button calls POST /upload (FAILS — no such endpoint)
```

The cell can build the frontend but has no backend to support new capabilities. The only backend endpoints are the ones hardcoded in kernel/server.py.

### Problem 4: The tool-to-UI gap

The cell has `write()` to create files, but no way to:
- Receive uploaded files from the browser
- Stream responses (currently waits for full LLM response)
- Open WebSocket connections (for real-time terminal)
- Serve dynamic API responses (only static files via /p/*)

## What We've Considered

### Option A: Move UI to workspace/

```
GET / → serves workspace/ui/index.html (if exists, else bare default)
```

Pro: Cell can modify its own face.
Con: Still can't add backend endpoints. File upload still needs kernel support.

### Option B: Add generic endpoints to kernel

```
POST /upload     → save file to workspace/uploads/
GET  /files/*    → list/download workspace files
WS   /ws/terminal → shell into container
```

Pro: Covers common needs.
Con: We're guessing what the cell will need. Not general enough.

### Option C: Let the cell define its own API routes

The cell writes a Python file like `workspace/api/routes.py` and the kernel dynamically loads and mounts them. The cell can define any endpoint.

Pro: Truly general. The cell can add any backend capability.
Con: Security nightmare. The cell's code runs inside the server process. A bug in a cell-defined route could crash the entire server. Also breaks the read-only kernel principle.

### Option D: The cell runs its own server

The cell can use `run()` to start a second server inside the container (e.g., on port 8001). Kernel proxies to it or the cell's pages call it directly.

Pro: Full isolation. Cell's server can crash without affecting kernel.
Con: Complex. Two servers in one container. Port management. Process supervision.

### Option E: Everything is a tool

Instead of adding endpoints, make file upload a TOOL. The cell's page uses JavaScript to read a file, convert to base64, and send it as a chat message: "Here's a file: [base64 data]". The cell processes it with its tools.

Pro: No kernel changes. Works today.
Con: Hacky. Size limits. Slow for large files. Not how the web works.

### Option F: Hybrid — small set of generic kernel endpoints + UI in workspace

Kernel provides:
- POST /chat (exists)
- POST /upload (new — generic file receiver)
- GET /files (new — file browser API)
- GET /p/* (exists — static files)
- GET / → workspace/ui/index.html

The cell builds its UI in workspace/ui/ and uses these generic endpoints.
For anything beyond this, the cell uses Option D (runs its own server via `run()`).

Pro: Covers 90% of needs. Cell controls its UI. Escape hatch exists.
Con: Still not fully general. The 10% edge cases require running a second server.

## The Deeper Question

The fundamental tension is:

**Kernel must be immutable (security)** vs **Cell must be able to add any capability (generality)**

In Claude Code (the CLI), there's no such tension — the tools run locally with full access. But in a deployed container, the boundary between "what the cell can do" and "what requires server changes" is the core architectural question.

### What would make this truly "water"?

A truly general cell would be able to:
1. Modify its own UI ✓ (if UI is in workspace)
2. Add new backend endpoints ✗ (kernel is read-only)
3. Handle file uploads ✗ (no endpoint)
4. Stream responses ✗ (no WebSocket in current design)
5. Run background processes ✗ (only request-response)
6. Expose new APIs to external systems ✗ (only /chat and /p/*)

### Does the 2-git-repo design hold up?

```
Project git: kernel/, cell.yaml, Dockerfile
Workspace git: pages/, tools/, files/, ui/
```

This split works IF the kernel is truly generic enough. If we keep adding "one more endpoint" to kernel every time the cell needs something, the kernel grows and the separation erodes.

The ideal: kernel is SO generic that it NEVER needs to change. All new capabilities come through workspace.

## Questions for the Reviewer

1. What's the cleanest way to let the cell add backend capabilities without compromising kernel immutability?
2. Is Option F (generic endpoints + workspace UI) good enough, or is there a more elegant pattern?
3. Should the cell be able to run its own processes (Option D)? Is that too complex for an MVP?
4. Is there a pattern from other systems (Smalltalk images, Plan 9, capability-based OS, WASM components) that solves this tension better?
5. How would you handle file upload specifically — generic kernel endpoint or cell-side workaround?
6. Does the 2-git-repo split (project vs workspace) support long-term evolution, or will it create friction?
