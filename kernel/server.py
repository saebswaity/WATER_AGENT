"""Server — thin HTTP layer. FastAPI serves the terminal UI, chat, and workspace pages."""

import logging
import os
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse

from kernel import memory, agent
from kernel.tools import init_workspace_git, WORKSPACE, CELL_ROOT

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
logger = logging.getLogger("water")

# CELL_ROOT and WORKSPACE imported from kernel.tools

app = FastAPI(title="Water Container", version="0.1.0")


@app.on_event("startup")
async def startup():
    memory.init()
    init_workspace_git()
    logger.info("Cell alive.")


# ── Chat endpoint (the core) ────────────────────────────────

@app.post("/chat")
async def chat(request: Request):
    body = await request.json()
    message = body.get("message", "")
    conversation_id = body.get("conversation_id")

    if not message.strip():
        return JSONResponse({"reply": "", "actions": [], "conversation_id": conversation_id})

    result = await agent.run(message, conversation_id)
    return JSONResponse(result)


# ── Serve workspace pages ────────────────────────────────────

@app.get("/p/{path:path}")
async def serve_page(path: str):
    """Serve files from workspace/pages/. The cell creates these."""
    file_path = (WORKSPACE / "pages" / path).resolve()

    # Security: stay inside workspace
    if not str(file_path).startswith(str(WORKSPACE.resolve())):
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    if not file_path.exists():
        return JSONResponse(status_code=404, content={"error": f"/{path} not found"})

    return FileResponse(file_path)


# ── Conversations ────────────────────────────────────────────

@app.get("/conversations")
async def list_conversations():
    return memory.list_conversations()


# ── Terminal UI ──────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Water Container</title>
<style>
  @font-face{font-family:'CascadiaMono';src:local('Cascadia Mono'),local('Consolas'),local('Lucida Console');}
  *{margin:0;padding:0;box-sizing:border-box;}
  body{background:#0c0c0c;color:#ccc;font-family:'Cascadia Mono','Consolas','Lucida Console','Courier New',monospace;height:100vh;display:flex;flex-direction:column;font-size:14px;}
  ::selection{background:#264f78;color:#fff;}

  #output{flex:1;overflow-y:auto;padding:12px 16px 0;white-space:pre-wrap;word-wrap:break-word;line-height:1.4;}
  .line{min-height:19px;margin-bottom:1px;}
  .user{color:#3b78ff;}
  .cell{color:#ccc;}
  .sys{color:#555;}
  .act{color:#16c60c;font-size:12px;}
  .typing{color:#444;}

  #input-row{display:flex;padding:4px 16px 12px;}
  #prompt{color:#3b78ff;padding-right:8px;line-height:19px;font-weight:bold;}
  #input{flex:1;background:transparent;border:none;color:#ccc;font-family:inherit;font-size:inherit;outline:none;line-height:19px;caret-color:#ccc;}
  #info-btn{background:none;border:1px solid #333;color:#555;padding:2px 10px;cursor:pointer;font-family:inherit;font-size:12px;margin-left:8px;}
  #info-btn:hover{color:#3b78ff;border-color:#3b78ff;}

  #guide{display:none;position:fixed;inset:0;background:rgba(12,12,12,0.95);z-index:10;padding:3rem;overflow-y:auto;}
  #guide .c{max-width:600px;margin:0 auto;color:#999;font-size:13px;line-height:1.7;}
  #guide h2{color:#3b78ff;font-size:14px;margin-bottom:1rem;}
  #guide .x{color:#555;cursor:pointer;float:right;font-size:18px;}
  #guide .x:hover{color:#fff;}
  #guide code{color:#16c60c;background:#1a1a1a;padding:1px 4px;}
  #guide .s{margin-bottom:1.5rem;}
</style>
</head>
<body>

<div id="output">
<div class="line sys">Water Container v0.1.0</div>
<div class="line sys">Type anything. I'll become what you need.</div>
<div class="line sys"></div>
</div>

<div id="input-row">
  <span id="prompt">&gt;</span>
  <input type="text" id="input" autofocus autocomplete="off" spellcheck="false" />
  <button id="info-btn" onclick="toggleGuide()">?</button>
</div>

<div id="guide">
  <div class="c">
    <span class="x" onclick="toggleGuide()">&times;</span>
    <h2>Water Container</h2>
    <div class="s">A cell. The minimal unit of a living web.<br>It starts as water. It takes the shape of what you need.</div>
    <div class="s"><strong style="color:#3b78ff;">What is this?</strong><br>An LLM-powered environment with tools: <code>read</code>, <code>write</code>, <code>run</code>, <code>search</code>, <code>web</code>.<br>It can build anything inside its container: pages, APIs, games, tools.</div>
    <div class="s"><strong style="color:#3b78ff;">Try saying:</strong><br>
      <code>"What can you do?"</code><br>
      <code>"Build me a tic-tac-toe game"</code><br>
      <code>"Make a calculator page"</code><br>
      <code>"Search the web for Python docs"</code><br>
      <code>"Show me your files"</code><br>
      <code>"Create a tool that converts CSV to JSON"</code></div>
    <div class="s"><strong style="color:#3b78ff;">Pages</strong><br>Files created in <code>workspace/pages/</code> are served at <code>/p/filename</code></div>
    <div class="s"><strong style="color:#3b78ff;">Tools</strong><br>5 core tools (read, write, run, search, web) can never be deleted.<br>The cell can build new tools in <code>workspace/tools/</code>.</div>
    <div class="s" style="color:#333;font-style:italic;">"Be water, my friend."</div>
  </div>
</div>

<script>
const out = document.getElementById('output');
const inp = document.getElementById('input');
let convId = null;

inp.addEventListener('keydown', e => { if (e.key === 'Enter') send(); });

async function send() {
  const text = inp.value.trim();
  if (!text) return;
  add('user', '> ' + text);
  inp.value = '';
  inp.disabled = true;
  const t = add('typing', '...');

  try {
    const r = await fetch('/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text, conversation_id: convId}),
    });
    const data = await r.json();
    t.remove();

    if (data.conversation_id) convId = data.conversation_id;

    // Show actions
    if (data.actions && data.actions.length > 0) {
      for (const a of data.actions) add('act', '  > ' + a);
    }

    add('cell', data.reply || '(no response)');
  } catch(e) {
    t.remove();
    add('cell', 'error: ' + e.message);
  }

  add('sys', '');
  inp.disabled = false;
  inp.focus();
}

function add(cls, text) {
  const d = document.createElement('div');
  d.className = 'line ' + cls;
  d.textContent = text;
  out.appendChild(d);
  out.scrollTop = out.scrollHeight;
  return d;
}

function toggleGuide() {
  const g = document.getElementById('guide');
  g.style.display = g.style.display === 'block' ? 'none' : 'block';
}
</script>
</body>
</html>"""
