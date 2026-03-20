# Architecture Report: The Self-Modifying Cell

## 1. Reframing the Problem

The ARCHITECTURE_PROBLEM.md frames this as "kernel immutability vs cell generality." That's correct, but there's a sharper way to say it:

**The cell can talk OUT but nothing can talk IN.**

The cell has outbound capabilities: it can read, write, execute, search, and fetch URLs. But inbound? The only path from browser to cell is `POST /chat` — a single text channel. The cell can't receive files, can't handle custom HTTP requests, can't stream, can't accept webhooks.

This is like building a human that can speak and use their hands, but can only hear through a single tin-can telephone. The hands are powerful (tools), but the ears are bottlenecked.

The 6 problems from the doc all reduce to this:

| Problem | Root Cause |
|---------|-----------|
| Can't modify UI | UI is in kernel, not workspace (easy fix) |
| Can't add endpoints | No inbound path besides /chat |
| Can't handle uploads | No inbound binary channel |
| Can't stream | No persistent connection (WebSocket) |
| Can't run background work | `run()` has 30s timeout, blocks |
| Can't expose APIs | No inbound path besides /chat |

**5 of 6 problems are the same problem: no inbound channel.**

---

## 2. Analysis of Each Option

### Option A: Move UI to workspace/ — NECESSARY, NOT SUFFICIENT

**Verdict: Do this regardless. It's free.**

```python
# kernel/server.py — change GET /
@app.get("/")
async def root():
    ui = WORKSPACE / "ui" / "index.html"
    if ui.exists():
        return FileResponse(ui)
    return HTMLResponse(BARE_DEFAULT_HTML)  # minimal fallback
```

This is ~10 lines of change. The cell can then modify its own face. The kernel ships a bare-minimum default (text input + POST /chat), and the cell upgrades it over time.

**But it doesn't solve inbound capabilities.** A prettier chat is still just a chat.

### Option B: Generic endpoints — TEMPTING TRAP

Adding `/upload`, `/files`, `/ws/terminal` feels productive. But this path has no natural stopping point:

- First you add `/upload`. Then `/download`. Then `/mkdir`. Then `/delete`.
- Then someone needs `/stream`. Then `/webhook`. Then `/cron`.
- Each addition requires a kernel release. Each release breaks the "immutable kernel" promise.

**This is the "one more endpoint" disease.** It's how microservices turn into monoliths.

The only generic endpoints worth adding to the kernel are ones that are **truly primitive** — capabilities that can't be composed from existing tools. More on this in the recommendation.

### Option C: Cell defines routes — CORRECT INSTINCT, WRONG MECHANISM

Loading cell-authored Python into the kernel process is dangerous not because the cell is malicious (it's your cell), but because **a bug in cell code crashes the kernel, and the kernel is the only thing that can restart the cell.**

If the kernel dies, there's no way to talk to the cell to fix it. You'd need to shell into the container manually. This breaks the self-healing property.

But the instinct is right: the cell should be able to define arbitrary request handlers. The mechanism just needs **process isolation**.

### Option D: Cell runs its own server — CORRECT ANSWER, NEEDS REFINEMENT

This is architecturally right but the doc undersells it and oversells the complexity.

**It's not "two servers in one container."** It's the kernel (infrastructure) + the cell's server (application). This is the standard sidecar pattern used in every service mesh (Envoy, Istio, Linkerd). The kernel IS the sidecar.

The complexity concerns are solvable:
- **Port management:** Fixed convention. Cell server = port 8001. Done.
- **Process supervision:** Kernel spawns it, restarts on crash. ~30 lines.
- **Routing:** `/x/*` proxies to localhost:8001. One route.

**But there's a gap:** the current `run()` tool has a 30s timeout and blocks. The cell can't start a long-running server with it. This needs a small kernel addition (a `daemon` tool or a convention).

### Option E: Everything is a tool — CLEVER HACK, NOT AN ARCHITECTURE

Base64-encoding a file into a chat message works for small things. It's the equivalent of faxing someone a photo instead of emailing it. Technically works. Not how you build systems.

This option is useful as a **fallback** for edge cases, not as the primary pattern.

### Option F: Hybrid — PRAGMATIC BUT UNSTABLE

Option F is what most teams would ship. It works for 6 months. Then someone needs one more thing, and you add it. Then another. Eventually your "generic kernel" has 15 endpoints and you've recreated Option B.

The hybrid is fine as an **MVP checkpoint** on the way to Option D. It's not a final architecture.

---

## 3. Patterns from Other Systems

### Plan 9: Everything is a file

In Plan 9 (Bell Labs, successor to Unix), every resource — network, graphics, processes — is a file in a filesystem. A web server is a directory you read from. A process is a directory you write to.

**Lesson for Water Container:** The workspace filesystem IS the API. If the cell writes `workspace/api/response.json`, the kernel serves it. If the cell writes `workspace/sidecar/server.py`, the kernel runs it. The filesystem is the contract between kernel and cell.

### Docker + Sidecar Pattern

In Kubernetes, a sidecar container handles cross-cutting concerns (logging, proxying, auth) while the main container handles business logic. The sidecar is infrastructure; the main container is application.

**Water Container inverts this:** the kernel is the sidecar (infrastructure: routing, memory, LLM access) and the cell's server is the main container (application: whatever the cell builds).

### Smalltalk Image

Smalltalk runs in a persistent image where everything is modifiable — including the IDE, the debugger, the compiler. There's no "read-only kernel."

**Lesson:** Total mutability is the most powerful but most dangerous option. Water Container's kernel/workspace split is the right compromise. But the cell should be able to modify everything in workspace/, including running servers.

### WASM Components

WebAssembly components run in sandboxed environments with explicit capability grants. A WASM module can only access what the host provides.

**Lesson:** The kernel should grant **capabilities**, not endpoints. "You can listen on port 8001" is a capability. "Here's a /upload endpoint" is an endpoint.

### CGI / PHP Model

In the oldest web pattern, the server simply **executes a script** for each request and returns the output. No persistent process needed.

**Lesson:** For simple cases, the kernel could execute cell scripts per-request (like custom tools work today). For complex cases, the cell runs a persistent server. Both patterns can coexist.

---

## 4. Recommended Architecture: The Three-Layer Cell

```
┌─────────────────────────────────────────────────┐
│                   BROWSER                        │
│                                                  │
│   GET /          →  Chat UI (from workspace/ui/) │
│   POST /chat     →  LLM conversation             │
│   GET /p/*       →  Static pages                  │
│   ANY /x/*       →  Cell's custom server          │
│   POST /upload   →  File receiver                 │
│   GET /ws        →  WebSocket (streaming)         │
└──────────┬──────────────────────────┬────────────┘
           │                          │
    ┌──────▼──────┐          ┌────────▼────────┐
    │   KERNEL    │          │  CELL SIDECAR   │
    │ (immutable) │  proxy   │  (workspace/)   │
    │             │ ──────── │                  │
    │ agent.py    │          │ Started by kernel│
    │ tools.py    │          │ Port 8001        │
    │ memory.py   │          │ Auto-restart     │
    │ server.py   │          │ Cell-authored    │
    └─────────────┘          └─────────────────┘
```

### The Three Layers

**Layer 1: Kernel (immutable, ~5 endpoints, NEVER grows)**

| Endpoint | Purpose | Status |
|----------|---------|--------|
| `GET /` | Serve UI from workspace/ui/ or bare default | Change needed |
| `POST /chat` | LLM agent loop | Exists |
| `GET /p/*` | Static file serving | Exists |
| `GET /conversations` | List conversations | Exists |
| `POST /upload` | Save file to workspace/uploads/ | New |
| `GET /ws` | WebSocket for streaming | New |
| `ANY /x/*` | Reverse proxy to cell sidecar (port 8001) | New |

**That's it. 7 endpoints. This list never grows.**

Why `/upload` and `/ws` are in the kernel (not the sidecar):
- **Upload:** The cell needs to receive files even BEFORE it has a sidecar running. A file upload is as primitive as `write()` — it's just write-from-browser instead of write-from-LLM. One endpoint, fixed path (workspace/uploads/), no logic.
- **WebSocket:** Streaming LLM responses is a kernel concern, not an application concern. The `/chat` → `/ws` upgrade is about how the agent loop delivers results, which is kernel territory.

**Layer 2: Cell Sidecar (optional, cell-authored, auto-managed)**

If `workspace/sidecar/main.py` exists, the kernel:
1. Starts it as a subprocess on port 8001
2. Proxies all `/x/*` requests to it
3. Watches the file for changes → auto-restarts
4. Restarts on crash (with backoff)

The cell creates this with its existing `write()` tool:

```
User: "I need a file upload API with thumbnailing"
Cell: *writes workspace/sidecar/main.py*
      *writes workspace/sidecar/requirements.txt*
      *runs: pip install -r workspace/sidecar/requirements.txt*
      → Sidecar auto-starts
      → Available at /x/upload, /x/thumbnails, etc.
```

**The cell builds its own backend. The kernel just proxies.**

**Layer 3: Workspace (the cell's world)**

```
workspace/
├── ui/              ← Chat interface (served at /)
│   ├── index.html
│   ├── style.css
│   └── app.js
├── pages/           ← Static pages (served at /p/*)
├── tools/           ← Custom LLM tools (.json + .py)
├── sidecar/         ← Cell's own server (proxied at /x/*)
│   └── main.py
├── uploads/         ← Files from browser (via POST /upload)
└── data/            ← Anything else
```

### What Changes in the Kernel

**4 additions to kernel/server.py (~80 lines total):**

```python
# 1. Serve UI from workspace (replacing hardcoded HTML)
@app.get("/")
async def root():
    ui = WORKSPACE / "ui" / "index.html"
    if ui.exists():
        return FileResponse(ui)
    return HTMLResponse(BARE_DEFAULT)

# 2. File upload
@app.post("/upload")
async def upload(file: UploadFile):
    dest = WORKSPACE / "uploads" / file.filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(await file.read())
    return {"path": f"workspace/uploads/{file.filename}"}

# 3. WebSocket for streaming
@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    # Stream agent responses token-by-token
    ...

# 4. Reverse proxy to sidecar
@app.api_route("/x/{path:path}", methods=["GET","POST","PUT","DELETE"])
async def proxy(path: str, request: Request):
    async with httpx.AsyncClient() as client:
        resp = await client.request(
            method=request.method,
            url=f"http://localhost:8001/{path}",
            content=await request.body(),
            headers=dict(request.headers),
        )
        return Response(resp.content, resp.status_code, dict(resp.headers))
```

**1 addition to kernel/tools.py (~20 lines):**

```python
# daemon tool — start/stop background processes
def tool_daemon(action, command=None):
    if action == "start":
        proc = subprocess.Popen(command, shell=True, cwd=WORKSPACE)
        return f"Started PID {proc.pid}"
    elif action == "stop":
        os.kill(pid, signal.SIGTERM)
        return "Stopped"
    elif action == "status":
        return "running" or "stopped"
```

**1 addition to server.py startup (~30 lines):**

```python
# Sidecar manager — start cell's server if it exists
async def manage_sidecar():
    sidecar = WORKSPACE / "sidecar" / "main.py"
    if sidecar.exists():
        proc = subprocess.Popen(["python", str(sidecar)], cwd=WORKSPACE)
        # Watch for changes, restart on crash
```

**Total kernel changes: ~130 lines across 2 files.**

After this, the kernel NEVER changes again. Every new capability comes through workspace/.

---

## 5. Why This Works (Properties)

### Property 1: Kernel Convergence
The kernel has a finite, small set of responsibilities:
- Route requests (7 endpoints, fixed)
- Run the agent loop (agent.py, unchanged)
- Execute tools (tools.py, +1 tool)
- Store memory (memory.py, unchanged)
- Manage sidecar process (new, ~30 lines)

There's no "one more endpoint" pressure because `/x/*` catches everything.

### Property 2: Unlimited Cell Capability
The cell can:
- Modify its UI → write to workspace/ui/
- Add backend endpoints → write workspace/sidecar/main.py
- Handle file uploads → kernel provides /upload, OR cell's sidecar handles it
- Stream data → kernel provides /ws, OR cell's sidecar uses WebSocket
- Run background jobs → daemon tool or sidecar process
- Expose APIs → /x/* proxies to sidecar

**Everything in the ARCHITECTURE_PROBLEM.md checklist is covered:**

| Capability | How |
|-----------|-----|
| 1. Modify own UI | workspace/ui/ served at / |
| 2. Add backend endpoints | workspace/sidecar/ proxied at /x/* |
| 3. Handle file uploads | POST /upload (kernel) or /x/upload (sidecar) |
| 4. Stream responses | GET /ws (kernel) |
| 5. Run background processes | daemon tool |
| 6. Expose APIs | /x/* proxy |

### Property 3: Crash Isolation
- Cell sidecar crashes → kernel restarts it. Chat still works.
- Cell UI breaks → kernel serves bare default. Chat still works.
- Cell tool bugs → subprocess dies. Agent loop continues.
- Kernel is the ONE thing that can't crash, and it's the ONE thing the cell can't modify.

### Property 4: Progressive Complexity
A new cell starts simple:
1. Day 1: Just chat. No UI, no sidecar. Bare default.
2. Day 2: Cell builds workspace/ui/index.html. Custom chat interface.
3. Day 3: Cell builds workspace/tools/. Custom LLM tools.
4. Day 5: Cell builds workspace/sidecar/main.py. Custom API.
5. Day 10: Cell has a full web app with custom backend, real-time features, file handling.

Each layer is optional. The cell grows into complexity as needed.

### Property 5: The 2-Git-Repo Design Holds

```
Project git (kernel developers):
  kernel/          ← immutable engine
  cell.yaml        ← identity config
  Dockerfile       ← container spec

Workspace git (the cell itself):
  ui/              ← the cell's face
  pages/           ← static creations
  tools/           ← LLM tool extensions
  sidecar/         ← custom backend
  uploads/         ← received files
  data/            ← everything else
```

This split is clean because the kernel never needs to change. The workspace git captures the cell's entire evolution — UI, tools, backend, data — in one timeline.

---

## 6. Implementation Order

### Phase 1: Move UI to workspace (1 hour)

1. Extract hardcoded HTML from server.py into `workspace/ui/index.html`
2. Change `GET /` to serve from workspace/ui/ with bare fallback
3. Cell can now modify its own interface

**Risk: Zero.** Fully backward compatible.

### Phase 2: Add /upload endpoint (30 minutes)

1. Add `POST /upload` → saves to `workspace/uploads/`
2. Add `GET /files/*` → serves from `workspace/uploads/`
3. Cell's UI can now include file upload buttons

**Risk: Low.** Simple file I/O, same security model as write().

### Phase 3: Add /x/* reverse proxy + sidecar management (2-3 hours)

1. Add sidecar startup logic to server.py
2. Add `/x/*` proxy route
3. Add file watcher for auto-restart
4. Add crash recovery with exponential backoff
5. Add `daemon` tool to tools.py

**Risk: Medium.** Process management is the hardest part. Keep it simple: start, stop, restart, that's it.

### Phase 4: Add WebSocket streaming (2-3 hours)

1. Add `GET /ws` WebSocket endpoint
2. Modify agent loop to yield tokens instead of batching
3. Update UI to consume WebSocket stream

**Risk: Medium.** Requires changes to agent.py's core loop. But the change is additive (streaming is opt-in, /chat still works).

### Phase 5: Ship it. Kernel is done.

After these 4 phases, the kernel is complete. Version 1.0. Every future capability comes through workspace/.

---

## 7. Answers to the 6 Questions

**Q1: Cleanest way to let the cell add backend capabilities without compromising kernel immutability?**

Reverse proxy. The kernel proxies `/x/*` to the cell's own server on port 8001. The cell writes its server in workspace/sidecar/. The kernel starts it, proxies to it, restarts on crash. The kernel never loads or executes cell-authored code in its own process.

**Q2: Is Option F good enough, or is there a more elegant pattern?**

Option F is a fine MVP, but the reverse proxy (Option D, refined) is the convergent architecture. Option F will grow endpoints over time; Option D won't. Do Option F's easy parts (move UI, add /upload) immediately, then add the proxy. You get Option F's quick wins without its long-term drift.

**Q3: Should the cell be able to run its own processes?**

Yes. This is what makes it truly "water." But keep it simple for MVP: one sidecar convention (`workspace/sidecar/main.py`), one port (8001), one proxy route (`/x/*`). Don't build a full process manager. If the cell needs multiple processes, it manages them inside its sidecar.

**Q4: Pattern from other systems?**

The **sidecar/service mesh pattern** from Kubernetes is the closest analogue. The kernel is Envoy (infrastructure proxy), the cell's sidecar is the application. Also draws from **Plan 9** (filesystem as API contract) and **CGI** (execute scripts per request, which is how custom tools already work).

**Q5: How to handle file upload specifically?**

Both. Add a simple `POST /upload → workspace/uploads/` to the kernel (it's as primitive as the `write` tool). For advanced upload handling (validation, thumbnailing, virus scanning), the cell builds that in its sidecar. The kernel endpoint is the "tin can" — functional but basic. The sidecar endpoint is the "telephone" — full-featured.

**Q6: Does the 2-git-repo split support long-term evolution?**

Yes, IF the kernel converges (stops changing). The architecture above achieves convergence in 4 phases. After that, the project git is stable infrastructure and the workspace git is a living record of everything the cell has built and become. The split is clean and durable.

---

## 8. The One Sentence Summary

**Add a reverse proxy (`/x/*` → port 8001) and let the cell author its own server in `workspace/sidecar/` — this is the ONE addition that makes the kernel permanently complete and the cell permanently unlimited.**
