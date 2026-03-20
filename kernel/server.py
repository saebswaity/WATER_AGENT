"""Server — thin HTTP layer. Routes, proxies, streams. Never grows beyond this.

Endpoints:
  GET  /           → workspace/ui/index.html (or bare fallback)
  POST /chat       → agent loop (returns JSON)
  GET  /stream     → SSE streaming agent loop
  POST /upload     → save file to workspace/uploads/
  GET  /p/*        → static files from workspace/pages/
  GET  /f/*        → serve any file from workspace/ (images, uploads, data)
  GET  /conversations → list conversations
  ANY  /x/*        → reverse proxy to cell sidecar (port 8001)
"""

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse, StreamingResponse, Response

from kernel import memory, agent
from kernel.tools import init_workspace_git, WORKSPACE, PROJECT_ROOT

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
logger = logging.getLogger("water")

app = FastAPI(title="Water Container", version="0.2.0")

# ── Sidecar process management ────────────────────────────────

_sidecar_proc = None
SIDECAR_PORT = 8001


def _start_sidecar():
    """Start the cell's sidecar server if workspace/sidecar/main.py exists."""
    global _sidecar_proc
    sidecar_main = WORKSPACE / "sidecar" / "main.py"
    if not sidecar_main.exists():
        return

    if _sidecar_proc and _sidecar_proc.poll() is None:
        return  # already running

    try:
        _sidecar_proc = subprocess.Popen(
            [sys.executable, str(sidecar_main)],
            cwd=str(WORKSPACE),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        logger.info(f"Sidecar started (PID {_sidecar_proc.pid})")
    except Exception as e:
        logger.error(f"Sidecar failed to start: {e}")


def _stop_sidecar():
    """Stop the sidecar process."""
    global _sidecar_proc
    if _sidecar_proc and _sidecar_proc.poll() is None:
        _sidecar_proc.terminate()
        try:
            _sidecar_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _sidecar_proc.kill()
        logger.info("Sidecar stopped")
    _sidecar_proc = None


# ── Startup / Shutdown ─────────────────────────────────────────

@app.on_event("startup")
async def startup():
    memory.init()
    init_workspace_git()
    _start_sidecar()
    logger.info("Cell alive.")


@app.on_event("shutdown")
async def shutdown():
    _stop_sidecar()


# ── Phase 1: Serve UI from workspace (safe fallback) ──────────

BARE_DEFAULT = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Water Container</title>
<style>*{margin:0;padding:0;box-sizing:border-box}body{background:#0c0c0c;color:#ccc;font-family:monospace;height:100vh;display:flex;flex-direction:column;font-size:14px}
#o{flex:1;overflow-y:auto;padding:12px 16px;white-space:pre-wrap;line-height:1.4}
.u{color:#3b78ff}.c{color:#ccc}.s{color:#555}.a{color:#16c60c;font-size:12px}
#r{display:flex;padding:4px 16px 12px}#p{color:#3b78ff;padding-right:8px;font-weight:bold}
#i{flex:1;background:0;border:0;color:#ccc;font-family:inherit;font-size:inherit;outline:0}</style></head>
<body><div id="o"><div class="s">Water Container [safe mode]</div><div class="s">The custom UI is missing or broken. Using bare fallback.</div><div class="s"></div></div>
<div id="r"><span id="p">&gt;</span><input id="i" autofocus autocomplete="off"/></div>
<script>
const o=document.getElementById('o'),i=document.getElementById('i');let c=null;
i.onkeydown=e=>{if(e.key==='Enter')s()};
async function s(){const t=i.value.trim();if(!t)return;a('u','> '+t);i.value='';i.disabled=true;
try{const r=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:t,conversation_id:c})});
const d=await r.json();if(d.conversation_id)c=d.conversation_id;if(d.actions)for(const x of d.actions)a('a','  > '+x);a('c',d.reply||'(no response)');}
catch(e){a('c','error: '+e.message)}a('s','');i.disabled=false;i.focus()}
function a(cls,t){const d=document.createElement('div');d.className=cls;d.textContent=t;o.appendChild(d);o.scrollTop=o.scrollHeight}
</script></body></html>"""


KERNEL_UI = PROJECT_ROOT / "kernel" / "ui" / "index.html"


@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve UI from kernel/ui/index.html (immutable), fallback to bare default."""
    if KERNEL_UI.exists():
        try:
            return FileResponse(KERNEL_UI)
        except Exception:
            pass
    return HTMLResponse(BARE_DEFAULT)


# ── Phase 2: File upload ──────────────────────────────────────

@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    """Save uploaded file to workspace/uploads/. Returns the path."""
    uploads_dir = WORKSPACE / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    # Sanitize filename
    safe_name = file.filename.replace("..", "").replace("/", "_").replace("\\", "_")
    if not safe_name:
        return JSONResponse(status_code=400, content={"error": "invalid filename"})

    dest = uploads_dir / safe_name
    content = await file.read()
    dest.write_bytes(content)

    logger.info(f"Upload: {safe_name} ({len(content)} bytes)")
    return JSONResponse({"path": f"uploads/{safe_name}", "size": len(content)})


# ── Core: Chat endpoint ──────────────────────────────────────

@app.post("/chat")
async def chat(request: Request):
    body = await request.json()
    message = body.get("message", "")
    conversation_id = body.get("conversation_id")

    if not message.strip():
        return JSONResponse({"reply": "", "actions": [], "conversation_id": conversation_id})

    model = body.get("model")
    result = await agent.run(message, conversation_id, model_override=model)

    # Check if sidecar was created during this turn
    _start_sidecar()

    return JSONResponse(result)


# ── Phase 4: SSE streaming ───────────────────────────────────

@app.get("/stream")
async def stream(request: Request):
    """SSE endpoint for streaming agent responses."""
    message = request.query_params.get("message", "")
    conversation_id = request.query_params.get("conversation_id")
    model = request.query_params.get("model")

    if not message.strip():
        return JSONResponse({"error": "empty message"})

    async def event_stream():
        async for event in agent.run_stream(message, conversation_id, model_override=model):
            yield f"data: {json.dumps(event)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ── Serve workspace pages ────────────────────────────────────

@app.get("/p/{path:path}")
async def serve_page(path: str):
    """Serve files from workspace/pages/."""
    file_path = (WORKSPACE / "pages" / path).resolve()

    if not str(file_path).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    if not file_path.exists():
        return JSONResponse(status_code=404, content={"error": f"/{path} not found"})

    return FileResponse(file_path)


# ── Serve workspace files (images, uploads, data, etc.) ──────

@app.get("/f/{path:path}")
async def serve_file(path: str):
    """Serve any file from workspace/. Used for images, uploads, data files, etc.
    Example: /f/images/cat.jpg, /f/uploads/doc.pdf"""
    file_path = (WORKSPACE / path).resolve()

    if not str(file_path).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    if not file_path.exists() or not file_path.is_file():
        return JSONResponse(status_code=404, content={"error": f"{path} not found"})

    return FileResponse(file_path)


# ── Health check ─────────────────────────────────────────────

@app.get("/health")
async def health():
    return JSONResponse({"status": "ok"})


# ── Conversations ────────────────────────────────────────────

@app.get("/conversations")
async def list_conversations():
    return memory.list_conversations()


# ── Web Terminal ─────────────────────────────────────────────

@app.get("/terminal", response_class=HTMLResponse)
async def terminal_page():
    """Web terminal for running shell commands inside the container."""
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Terminal — Water Container</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{background:#0c0c0c;color:#ccc;font-family:'Cascadia Mono','Consolas','Lucida Console','Courier New',monospace;height:100vh;display:flex;flex-direction:column;font-size:13px}
  ::selection{background:#264f78;color:#fff}
  #output{flex:1;overflow-y:auto;padding:12px 16px 0;white-space:pre-wrap;word-wrap:break-word;line-height:1.4}
  .cmd{color:#16c60c}.out{color:#ccc}.err{color:#e74c3c}.info{color:#555}
  #bar{display:flex;align-items:center;padding:4px 16px 12px;background:#0c0c0c}
  #cwd{color:#3b78ff;font-size:12px;margin-right:8px;white-space:nowrap}
  #prompt{color:#16c60c;margin-right:6px;font-weight:bold}
  #input{flex:1;background:0;border:0;color:#ccc;font-family:inherit;font-size:inherit;outline:0;caret-color:#ccc}
  .top{display:flex;justify-content:space-between;align-items:center;padding:8px 16px;border-bottom:1px solid #111}
  .top a{color:#555;font-size:12px;text-decoration:none}.top a:hover{color:#3b78ff}
  .title{color:#16c60c;font-size:12px}
</style></head><body>
<div class="top">
  <span class="title">container terminal</span>
  <div><a href="/">chat</a> &middot; <a href="/recover">recover</a> &middot; <a href="/p/about.html">about</a></div>
</div>
<div id="output">
<div class="info">Water Container — Shell Access</div>
<div class="info">Working directory: /workspace</div>
<div class="info">Type commands. Use 'cd' to change directory.</div>
<div class="info"></div>
</div>
<div id="bar">
  <span id="cwd">workspace/</span>
  <span id="prompt">$</span>
  <input id="input" autofocus autocomplete="off" spellcheck="false"/>
</div>
<script>
const out=document.getElementById('output');
const inp=document.getElementById('input');
const cwdEl=document.getElementById('cwd');
let cwd='.';
let history=[],histIdx=-1;

inp.addEventListener('keydown',e=>{
  if(e.key==='Enter')run();
  else if(e.key==='ArrowUp'){e.preventDefault();if(histIdx<history.length-1){histIdx++;inp.value=history[histIdx]}}
  else if(e.key==='ArrowDown'){e.preventDefault();if(histIdx>0){histIdx--;inp.value=history[histIdx]}else{histIdx=-1;inp.value=''}}
});

async function run(){
  const cmd=inp.value.trim();
  if(!cmd)return;
  history.unshift(cmd);histIdx=-1;
  add('cmd','$ '+cmd);
  inp.value='';inp.disabled=true;

  try{
    const r=await fetch('/terminal/exec',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({command:cmd,cwd:cwd})
    });
    const d=await r.json();
    if(d.stdout)add('out',d.stdout);
    if(d.stderr)add('err',d.stderr);
    if(d.returncode!==0)add('err','[exit '+d.returncode+']');
    if(d.cwd){cwd=d.cwd;cwdEl.textContent=cwd+'/'}
  }catch(e){add('err','Error: '+e.message)}

  inp.disabled=false;inp.focus();
}

function add(cls,text){
  const d=document.createElement('div');
  d.className=cls;d.textContent=text;
  out.appendChild(d);out.scrollTop=out.scrollHeight;
}
</script></body></html>"""


@app.post("/terminal/exec")
async def terminal_exec(request: Request):
    """Execute a shell command and return output. Used by the web terminal."""
    body = await request.json()
    command = body.get("command", "").strip()
    cwd = body.get("cwd", ".")

    if not command:
        return JSONResponse({"stdout": "", "stderr": "", "returncode": 0, "cwd": cwd})

    # Resolve cwd relative to PROJECT_ROOT
    work_dir = (WORKSPACE / cwd).resolve()

    # Security: must stay inside cell root
    if not str(work_dir).startswith(str(WORKSPACE.resolve())):
        return JSONResponse({"stdout": "", "stderr": "Access denied: outside container", "returncode": 1, "cwd": cwd})

    # Handle cd commands
    if command.startswith("cd "):
        target = command[3:].strip()
        if target == "~" or target == "":
            new_dir = WORKSPACE
        else:
            new_dir = (work_dir / target).resolve()

        if not str(new_dir).startswith(str(WORKSPACE.resolve())):
            return JSONResponse({"stdout": "", "stderr": "Access denied: outside container", "returncode": 1, "cwd": cwd})

        if new_dir.is_dir():
            new_cwd = str(new_dir.relative_to(WORKSPACE))
            return JSONResponse({"stdout": "", "stderr": "", "returncode": 0, "cwd": new_cwd})
        else:
            return JSONResponse({"stdout": "", "stderr": f"cd: {target}: No such directory", "returncode": 1, "cwd": cwd})

    try:
        r = subprocess.run(
            command, shell=True, capture_output=True, text=True,
            timeout=30, cwd=str(work_dir),
        )
        return JSONResponse({
            "stdout": (r.stdout or "")[:10000],
            "stderr": (r.stderr or "")[:5000],
            "returncode": r.returncode,
            "cwd": cwd,
        })
    except subprocess.TimeoutExpired:
        return JSONResponse({"stdout": "", "stderr": "Timed out (30s)", "returncode": 1, "cwd": cwd})
    except Exception as e:
        return JSONResponse({"stdout": "", "stderr": str(e), "returncode": 1, "cwd": cwd})


# ── Recovery: revert broken workspace changes ────────────────

@app.get("/recover", response_class=HTMLResponse)
async def recover():
    """Show workspace git log and let user revert changes. Hardcoded in kernel = always works."""
    try:
        log = subprocess.run(
            ["git", "log", "--oneline", "-20"],
            cwd=str(WORKSPACE), capture_output=True, text=True, timeout=5,
        )
        commits = log.stdout.strip()
    except Exception:
        commits = "(error reading git log)"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Recovery</title>
<style>*{{margin:0;padding:0;box-sizing:border-box}}body{{background:#0c0c0c;color:#ccc;font-family:monospace;padding:2rem;font-size:14px;line-height:1.6}}
h1{{color:#e74c3c;margin-bottom:1rem}}h2{{color:#3b78ff;margin:1.5rem 0 .5rem;font-size:14px}}
pre{{background:#111;padding:12px;margin:.5rem 0;overflow-x:auto}}
button{{background:#222;color:#ccc;border:1px solid #444;padding:6px 16px;cursor:pointer;font-family:inherit;font-size:13px;margin:4px}}
button:hover{{border-color:#e74c3c;color:#e74c3c}}
.ok{{color:#16c60c}}.err{{color:#e74c3c}}a{{color:#3b78ff}}</style></head>
<body>
<h1>Recovery Mode</h1>
<p>The cell broke something? Revert its last change here.</p>

<h2>Workspace Git Log</h2>
<pre>{commits}</pre>

<h2>Actions</h2>
<button onclick="revert(1)">Revert last 1 change</button>
<button onclick="revert(2)">Revert last 2 changes</button>
<button onclick="revert(3)">Revert last 3 changes</button>

<pre id="result"></pre>
<p style="margin-top:2rem"><a href="/">&larr; Back to terminal</a></p>

<script>
async function revert(n) {{
  const r = await fetch('/recover/revert?steps=' + n, {{method:'POST'}});
  document.getElementById('result').textContent = await r.text();
  setTimeout(() => location.reload(), 1000);
}}
async function resetUI() {{
  const r = await fetch('/recover/reset-ui', {{method:'POST'}});
  document.getElementById('result').textContent = await r.text();
}}
</script></body></html>"""


@app.post("/recover/revert")
async def recover_revert(request: Request):
    """Revert N workspace git commits."""
    steps = int(request.query_params.get("steps", "1"))
    if steps < 1 or steps > 10:
        return Response("Steps must be 1-10", status_code=400)
    try:
        r = subprocess.run(
            ["git", "revert", "--no-edit", f"HEAD~{steps-1}..HEAD"] if steps > 1
            else ["git", "revert", "--no-edit", "HEAD"],
            cwd=str(WORKSPACE), capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0:
            return Response(f"Reverted {steps} change(s). Refresh the page.")
        return Response(f"Revert failed:\n{r.stderr}", status_code=500)
    except Exception as e:
        return Response(f"Error: {e}", status_code=500)




# ── Phase 3: Reverse proxy to sidecar ────────────────────────

@app.api_route("/x/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def sidecar_proxy(path: str, request: Request):
    """Proxy all /x/* requests to the cell's sidecar on port 8001."""
    import httpx

    if not _sidecar_proc or _sidecar_proc.poll() is not None:
        # Try to start it
        _start_sidecar()
        if not _sidecar_proc or _sidecar_proc.poll() is not None:
            return JSONResponse(
                status_code=503,
                content={"error": "No sidecar running. Cell needs to create workspace/sidecar/main.py"}
            )

    url = f"http://127.0.0.1:{SIDECAR_PORT}/{path}"
    if request.url.query:
        url += f"?{request.url.query}"

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(
                method=request.method,
                url=url,
                content=await request.body(),
                headers={
                    k: v for k, v in request.headers.items()
                    if k.lower() not in ("host", "transfer-encoding")
                },
            )
            return Response(
                content=resp.content,
                status_code=resp.status_code,
                headers={
                    k: v for k, v in resp.headers.items()
                    if k.lower() not in ("transfer-encoding", "content-encoding")
                },
            )
    except httpx.ConnectError:
        return JSONResponse(status_code=502, content={"error": "Sidecar not responding. It may be starting up."})
    except Exception as e:
        return JSONResponse(status_code=502, content={"error": f"Proxy error: {e}"})
