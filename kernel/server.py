"""Server — thin HTTP layer. Routes, streams, receives. Multi-cell.

Endpoints:
  GET  /             → kernel UI
  POST /chat         → agent loop (JSON) — cell param selects agent
  GET  /stream       → SSE streaming — cell param selects agent
  POST /cells         → create a new cell
  POST /upload       → save file to workspace/uploads/
  GET  /p/*          → static files from workspace/pages/
  GET  /f/*          → serve any workspace file
  GET  /cells        → list available cells
  GET  /conversations → list conversations
  GET  /health       → health check
"""

import json
import asyncio
import logging
import subprocess
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, StreamingResponse, Response

from kernel import memory, agent
from kernel.tools import init_workspace_git, WORKSPACE, PROJECT_ROOT, NOTIFICATIONS_FILE

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
logger = logging.getLogger("water")

app = FastAPI(title="Water Container", version="0.3.0")


# ── Startup ──────────────────────────────────────────────────

@app.on_event("startup")
async def startup():
    memory.init()
    init_workspace_git()
    logger.info("Cell alive.")


# ── Serve UI ─────────────────────────────────────────────────

BARE_DEFAULT = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Water Container</title>
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#0c0c0c;color:#ccc;font-family:monospace;height:100vh;display:flex;flex-direction:column;font-size:14px}
#o{flex:1;overflow-y:auto;padding:12px 16px;white-space:pre-wrap;line-height:1.4}
.u{color:#3b78ff}.c{color:#ccc}.s{color:#555}.a{color:#16c60c;font-size:12px}
#r{display:flex;padding:4px 16px 12px}#p{color:#3b78ff;padding-right:8px;font-weight:bold}
#i{flex:1;background:0;border:0;color:#ccc;font-family:inherit;font-size:inherit;outline:0}</style></head>
<body><div id="o"><div class="s">Water Container [safe mode]</div></div>
<div id="r"><span id="p">&gt;</span><input id="i" autofocus autocomplete="off"/></div>
<script>
const o=document.getElementById('o'),i=document.getElementById('i');let c=null;
i.onkeydown=e=>{if(e.key==='Enter')s()};
async function s(){const t=i.value.trim();if(!t)return;a('u','> '+t);i.value='';i.disabled=true;
try{const r=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:t,conversation_id:c})});
const d=await r.json();if(d.conversation_id)c=d.conversation_id;a('c',d.reply||'(no response)');}
catch(e){a('c','error: '+e.message)}a('s','');i.disabled=false;i.focus()}
function a(cls,t){const d=document.createElement('div');d.className=cls;d.textContent=t;o.appendChild(d);o.scrollTop=o.scrollHeight}
</script></body></html>"""

KERNEL_UI = PROJECT_ROOT / "kernel" / "ui" / "index.html"


@app.get("/", response_class=HTMLResponse)
async def root():
    if KERNEL_UI.exists():
        try:
            return FileResponse(KERNEL_UI)
        except Exception:
            pass
    return HTMLResponse(BARE_DEFAULT)


@app.get("/ui/{path:path}")
async def serve_ui_asset(path: str):
    """Serve kernel UI assets (CSS, JS). No-cache so dev changes show immediately."""
    ui_dir = PROJECT_ROOT / "kernel" / "ui"
    file_path = (ui_dir / path).resolve()
    if not str(file_path).startswith(str(ui_dir.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    if not file_path.exists() or not file_path.is_file():
        return JSONResponse(status_code=404, content={"error": "not found"})
    return FileResponse(file_path, headers={"Cache-Control": "no-cache"})


# ── Chat (JSON) ──────────────────────────────────────────────

@app.post("/chat")
async def chat(request: Request):
    body = await request.json()
    message = body.get("message", "")
    conversation_id = body.get("conversation_id")
    cell_id = body.get("cell", "water")
    model = body.get("model")

    if not message.strip():
        return JSONResponse({"reply": "", "actions": [], "conversation_id": conversation_id})

    result = await agent.run(message, conversation_id, model_override=model, cell_id=cell_id)
    return JSONResponse(result)


# ── Stream (SSE) ─────────────────────────────────────────────

@app.get("/stream")
async def stream(request: Request):
    message = request.query_params.get("message", "")
    conversation_id = request.query_params.get("conversation_id")
    model = request.query_params.get("model")
    cell_id = request.query_params.get("cell", "water")

    if not message.strip():
        return JSONResponse({"error": "empty message"})

    async def event_stream():
        async for event in agent.run_stream(message, conversation_id, model_override=model, cell_id=cell_id):
            yield f"data: {json.dumps(event)}\n\n"
            # Action events need a real delay so the spinner renders before tool_done arrives
            if event.get("type") == "action":
                await asyncio.sleep(0.08)
            else:
                await asyncio.sleep(0)
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )




# ── Cells ────────────────────────────────────────────────────

@app.get("/cells")
async def list_cells_endpoint():
    return JSONResponse(agent.list_cells())


@app.post("/cells")
async def create_cell(request: Request):
    """Create a new cell. Body: {id, name, purpose, tools?, llm?}"""
    import yaml
    body = await request.json()
    cell_id = body.get("id", "").strip().lower().replace(" ", "_")
    if not cell_id:
        return JSONResponse(status_code=400, content={"error": "id is required"})
    if not cell_id.replace("_", "").replace("-", "").isalnum():
        return JSONResponse(status_code=400, content={"error": "id must be alphanumeric (plus _ and -)"})

    cell_file = agent.CELLS_DIR / f"{cell_id}.yaml"
    if cell_file.exists():
        return JSONResponse(status_code=409, content={"error": f"cell '{cell_id}' already exists"})

    cell_config = {
        "name": body.get("name", cell_id),
        "version": "0.1.0",
        "purpose": body.get("purpose", "I exist."),
        "llm": body.get("llm", {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "google/gemini-3-flash-preview",
            "max_tokens": 4000,
            "temperature": 0.3,
        }),
    }
    if "tools" in body:
        cell_config["tools"] = body["tools"]

    agent.CELLS_DIR.mkdir(parents=True, exist_ok=True)
    cell_file.write_text(yaml.dump(cell_config, default_flow_style=False))
    logger.info(f"Cell created: {cell_id}")
    return JSONResponse({"status": "created", "id": cell_id, "config": cell_config})


@app.delete("/cells/{cell_id}")
async def delete_cell(cell_id: str):
    """Delete a cell config. Cannot delete 'water' (the default)."""
    if cell_id == "water":
        return JSONResponse(status_code=403, content={"error": "cannot delete the default cell"})

    cell_file = agent.CELLS_DIR / f"{cell_id}.yaml"
    if not cell_file.exists():
        return JSONResponse(status_code=404, content={"error": f"cell '{cell_id}' not found"})

    cell_file.unlink()
    logger.info(f"Cell deleted: {cell_id}")
    return JSONResponse({"status": "deleted", "id": cell_id})


# ── Upload ───────────────────────────────────────────────────

@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    uploads_dir = WORKSPACE / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    safe_name = file.filename.replace("..", "").replace("/", "_").replace("\\", "_")
    if not safe_name:
        return JSONResponse(status_code=400, content={"error": "invalid filename"})
    dest = uploads_dir / safe_name
    content = await file.read()
    dest.write_bytes(content)
    return JSONResponse({"path": f"uploads/{safe_name}", "size": len(content)})


# ── Static files ─────────────────────────────────────────────

@app.get("/p/{path:path}")
async def serve_page(path: str):
    file_path = (WORKSPACE / "pages" / path).resolve()
    if not str(file_path).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    if not file_path.exists():
        return JSONResponse(status_code=404, content={"error": f"/{path} not found"})
    return FileResponse(file_path)


@app.get("/f/{path:path}")
async def serve_file(path: str):
    file_path = (WORKSPACE / path).resolve()
    if not str(file_path).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    if not file_path.exists() or not file_path.is_file():
        return JSONResponse(status_code=404, content={"error": f"{path} not found"})
    return FileResponse(file_path)


# ── Health / Conversations ───────────────────────────────────

@app.get("/ls/{path:path}")
@app.get("/ls")
async def list_dir(path: str = ""):
    """List directory contents. Returns JSON array of files/dirs."""
    target = (WORKSPACE / path).resolve() if path else WORKSPACE.resolve()
    if not str(target).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})
    if not target.exists() or not target.is_dir():
        return JSONResponse(status_code=404, content={"error": "not a directory"})

    items = []
    for f in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if f.name.startswith(".git"):
            continue
        rel = str(f.relative_to(WORKSPACE)).replace("\\", "/")
        item = {
            "name": f.name,
            "path": rel,
            "is_dir": f.is_dir(),
            "size": f.stat().st_size if f.is_file() else 0,
        }
        if f.is_file():
            item["ext"] = f.suffix.lower()
        items.append(item)
    return JSONResponse(items)


@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


@app.get("/notifications")
async def get_notifications(limit: int = 20):
    """Get recent notifications. Returns newest first."""
    if not NOTIFICATIONS_FILE.exists():
        return JSONResponse([])
    try:
        lines = NOTIFICATIONS_FILE.read_text(encoding="utf-8").strip().split("\n")
        notifications = []
        for line in reversed(lines):
            if line.strip():
                try:
                    notifications.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
            if len(notifications) >= limit:
                break
        return JSONResponse(notifications)
    except Exception:
        return JSONResponse([])


@app.delete("/notifications")
async def clear_notifications():
    """Clear all notifications."""
    if NOTIFICATIONS_FILE.exists():
        NOTIFICATIONS_FILE.unlink()
    return JSONResponse({"status": "cleared"})


@app.get("/conversations")
async def list_conversations():
    return memory.list_conversations()


@app.get("/cells/{cell_id}/conversations")
async def cell_conversations(cell_id: str):
    """Get recent conversations for a cell."""
    return JSONResponse(memory.get_cell_conversations(cell_id))


@app.get("/conversations/{conv_id}/messages")
async def conversation_messages(conv_id: str):
    """Get messages for a conversation."""
    msgs = memory.get_messages(conv_id, limit=50)
    return JSONResponse(msgs)


# ── Web Terminal ─────────────────────────────────────────────

@app.get("/terminal", response_class=HTMLResponse)
async def terminal_page():
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Terminal — Water Container</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{background:#0c0c0c;color:#ccc;font-family:'Cascadia Mono','Consolas',monospace;height:100vh;display:flex;flex-direction:column;font-size:13px}
  #output{flex:1;overflow-y:auto;padding:12px 16px 0;white-space:pre-wrap;line-height:1.4}
  .cmd{color:#16c60c}.out{color:#ccc}.err{color:#e74c3c}.info{color:#555}
  #bar{display:flex;align-items:center;padding:4px 16px 12px}
  #cwd{color:#3b78ff;font-size:12px;margin-right:8px}
  #prompt{color:#16c60c;margin-right:6px;font-weight:bold}
  #input{flex:1;background:0;border:0;color:#ccc;font-family:inherit;font-size:inherit;outline:0}
  .top{display:flex;justify-content:space-between;padding:8px 16px;border-bottom:1px solid #111}
  .top a{color:#555;font-size:12px;text-decoration:none}.top a:hover{color:#3b78ff}
  .title{color:#16c60c;font-size:12px}
</style></head><body>
<div class="top"><span class="title">terminal</span><div><a href="/">chat</a> &middot; <a href="/recover">recover</a> &middot; <a href="/p/docs.html">docs</a></div></div>
<div id="output"><div class="info">Water Container — Shell Access</div><div class="info"></div></div>
<div id="bar"><span id="cwd">./</span><span id="prompt">$</span><input id="input" autofocus autocomplete="off" spellcheck="false"/></div>
<script>
const out=document.getElementById('output'),inp=document.getElementById('input'),cwdEl=document.getElementById('cwd');
let cwd='.',history=[],histIdx=-1;
inp.addEventListener('keydown',e=>{
  if(e.key==='Enter')run();
  else if(e.key==='ArrowUp'){e.preventDefault();if(histIdx<history.length-1){histIdx++;inp.value=history[histIdx]}}
  else if(e.key==='ArrowDown'){e.preventDefault();if(histIdx>0){histIdx--;inp.value=history[histIdx]}else{histIdx=-1;inp.value=''}}
});
async function run(){
  const cmd=inp.value.trim();if(!cmd)return;
  history.unshift(cmd);histIdx=-1;add('cmd','$ '+cmd);inp.value='';inp.disabled=true;
  try{
    const r=await fetch('/terminal/exec',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command:cmd,cwd:cwd})});
    const d=await r.json();
    if(d.stdout)add('out',d.stdout);if(d.stderr)add('err',d.stderr);
    if(d.returncode!==0)add('err','[exit '+d.returncode+']');
    if(d.cwd){cwd=d.cwd;cwdEl.textContent=cwd+'/'}
  }catch(e){add('err','Error: '+e.message)}
  inp.disabled=false;inp.focus();
}
function add(cls,text){const d=document.createElement('div');d.className=cls;d.textContent=text;out.appendChild(d);out.scrollTop=out.scrollHeight;}
</script></body></html>"""


@app.post("/terminal/exec")
async def terminal_exec(request: Request):
    body = await request.json()
    command = body.get("command", "").strip()
    cwd = body.get("cwd", ".")
    if not command:
        return JSONResponse({"stdout": "", "stderr": "", "returncode": 0, "cwd": cwd})

    work_dir = (WORKSPACE / cwd).resolve()
    if not str(work_dir).startswith(str(WORKSPACE.resolve())):
        return JSONResponse({"stdout": "", "stderr": "Access denied", "returncode": 1, "cwd": cwd})

    if command.startswith("cd "):
        target = command[3:].strip()
        new_dir = WORKSPACE if target in ("~", "") else (work_dir / target).resolve()
        if not str(new_dir).startswith(str(WORKSPACE.resolve())):
            return JSONResponse({"stdout": "", "stderr": "Access denied", "returncode": 1, "cwd": cwd})
        if new_dir.is_dir():
            return JSONResponse({"stdout": "", "stderr": "", "returncode": 0, "cwd": str(new_dir.relative_to(WORKSPACE))})
        return JSONResponse({"stdout": "", "stderr": f"cd: {target}: No such directory", "returncode": 1, "cwd": cwd})

    try:
        r = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30, cwd=str(work_dir))
        return JSONResponse({"stdout": (r.stdout or "")[:10000], "stderr": (r.stderr or "")[:5000], "returncode": r.returncode, "cwd": cwd})
    except subprocess.TimeoutExpired:
        return JSONResponse({"stdout": "", "stderr": "Timed out (30s)", "returncode": 1, "cwd": cwd})
    except Exception as e:
        return JSONResponse({"stdout": "", "stderr": str(e), "returncode": 1, "cwd": cwd})


# ── Recovery ─────────────────────────────────────────────────

@app.get("/recover", response_class=HTMLResponse)
async def recover():
    try:
        log = subprocess.run(["git", "log", "--oneline", "-20"], cwd=str(WORKSPACE), capture_output=True, text=True, timeout=5)
        commits = log.stdout.strip()
    except Exception:
        commits = "(error)"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Recovery</title>
<style>*{{margin:0;padding:0;box-sizing:border-box}}body{{background:#0c0c0c;color:#ccc;font-family:monospace;padding:2rem;font-size:14px;line-height:1.6}}
h1{{color:#e74c3c;margin-bottom:1rem}}h2{{color:#3b78ff;margin:1.5rem 0 .5rem;font-size:14px}}
pre{{background:#111;padding:12px;margin:.5rem 0;overflow-x:auto}}
button{{background:#222;color:#ccc;border:1px solid #444;padding:6px 16px;cursor:pointer;font-family:inherit;font-size:13px;margin:4px}}
button:hover{{border-color:#e74c3c;color:#e74c3c}}a{{color:#3b78ff}}</style></head>
<body><h1>Recovery</h1><h2>Git Log</h2><pre>{commits}</pre>
<h2>Actions</h2>
<button onclick="revert(1)">Revert last 1</button>
<button onclick="revert(2)">Revert last 2</button>
<button onclick="revert(3)">Revert last 3</button>
<pre id="result"></pre><p style="margin-top:2rem"><a href="/">&larr; Back</a></p>
<script>
async function revert(n) {{
  const r = await fetch('/recover/revert?steps=' + n, {{method:'POST'}});
  document.getElementById('result').textContent = await r.text();
  setTimeout(() => location.reload(), 1000);
}}
</script></body></html>"""


@app.post("/recover/revert")
async def recover_revert(request: Request):
    steps = int(request.query_params.get("steps", "1"))
    if steps < 1 or steps > 10:
        return Response("Steps must be 1-10", status_code=400)
    try:
        r = subprocess.run(
            ["git", "revert", "--no-edit", f"HEAD~{steps-1}..HEAD"] if steps > 1
            else ["git", "revert", "--no-edit", "HEAD"],
            cwd=str(WORKSPACE), capture_output=True, text=True, timeout=10,
        )
        return Response(f"Reverted {steps} change(s)." if r.returncode == 0 else f"Failed:\n{r.stderr}", status_code=200 if r.returncode == 0 else 500)
    except Exception as e:
        return Response(f"Error: {e}", status_code=500)
