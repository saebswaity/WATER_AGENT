"""FastAPI application factory for the Water Container."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI

from kernel.db import init_all, BASE_DIR
from kernel.router import Router
from kernel.healing import HealingCycle

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("water")

# Global router instance
router_instance: Router | None = None
healing_task: asyncio.Task | None = None


async def healing_monitor():
    """Background task that checks for healing signals and runs experiments."""
    flag_path = BASE_DIR / "db" / "healing_needed"
    while True:
        await asyncio.sleep(5)
        try:
            if flag_path.exists():
                trigger_id = flag_path.read_text().strip()
                flag_path.unlink()

                logger.info(f"Healing monitor detected signal for {trigger_id}")

                healer = HealingCycle()
                cycle_id = healer.trigger(trigger_id)
                result = await healer.run_experiment(cycle_id)

                if result.get("status") == "pending_approval":
                    dna = healer.dna
                    approval_mode = dna["healing"]["approval_mode"]
                    if approval_mode == "auto":
                        healer.approve(cycle_id)
                        router_instance.reload()
                        logger.info(f"Auto-approved healing cycle {cycle_id}")
                    else:
                        logger.info(f"Healing cycle {cycle_id} awaiting manual approval")
        except Exception:
            logger.exception("Healing monitor error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global router_instance, healing_task

    # Initialize databases
    init_all()

    # Create router
    router_instance = Router()
    logger.info(f"Cell started: {router_instance.dna['identity']['name']} v{router_instance.dna['identity']['version']}")

    # Start healing monitor
    healing_task = asyncio.create_task(healing_monitor())

    yield

    # Shutdown
    if healing_task:
        healing_task.cancel()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Water Container",
        description="Self-healing webhook — a living web primitive",
        version="0.1.0",
        lifespan=lifespan,
    )

    from api.routes_webhook import webhook_router
    from api.routes_admin import admin_router
    from api.routes_agent import agent_router
    from api.routes_chat import chat_router

    app.include_router(webhook_router)
    app.include_router(admin_router, prefix="/admin")
    app.include_router(agent_router, prefix="/agent")
    app.include_router(chat_router)

    from fastapi.responses import HTMLResponse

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
  body{background:#0c0c0c;color:#cccccc;font-family:'Cascadia Mono','Consolas','Lucida Console','Courier New',monospace;height:100vh;display:flex;flex-direction:column;font-size:14px;letter-spacing:0.02em;}
  ::selection{background:#264f78;color:#fff;}

  #output{flex:1;overflow-y:auto;padding:12px 16px 0;white-space:pre-wrap;word-wrap:break-word;line-height:1.35;}
  #output .line{margin-bottom:1px;min-height:19px;}
  #output .user{color:#3b78ff;}
  #output .cell{color:#cccccc;}
  #output .sys{color:#666;}
  #output .typing{color:#444;}

  #input-row{display:flex;padding:4px 16px 12px;background:#0c0c0c;}
  #prompt{color:#3b78ff;padding-right:8px;line-height:19px;font-weight:bold;}
  #input{flex:1;background:transparent;border:none;color:#cccccc;font-family:inherit;font-size:inherit;outline:none;line-height:19px;letter-spacing:inherit;caret-color:#cccccc;}
  #info-btn{background:none;border:1px solid #333;color:#555;padding:2px 10px;cursor:pointer;font-family:inherit;font-size:12px;margin-left:8px;}
  #info-btn:hover{color:#3b78ff;border-color:#3b78ff;}

  #guide{display:none;position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(12,12,12,0.95);z-index:10;padding:3rem;overflow-y:auto;}
  #guide .content{max-width:600px;margin:0 auto;color:#999;font-size:13px;line-height:1.7;}
  #guide h2{color:#3b78ff;font-size:14px;margin-bottom:1rem;font-weight:bold;}
  #guide .close{color:#555;cursor:pointer;float:right;font-size:18px;}
  #guide .close:hover{color:#fff;}
  #guide code{color:#16c60c;background:#1a1a1a;padding:1px 4px;}
  #guide .section{margin-bottom:1.5rem;}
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
  <div class="content">
    <span class="close" onclick="toggleGuide()">&times;</span>
    <h2>Water Container</h2>

    <div class="section">
      A cell — the minimal unit of a living web.<br>
      It starts as water. It takes the shape of what you need.
    </div>

    <div class="section">
      <strong style="color:#3b78ff;">What is this?</strong><br>
      A sandboxed, self-modifying, LLM-powered environment.<br>
      Talk to it. Tell it what to become. It writes its own code,<br>
      tests it, and evolves — with your approval.
    </div>

    <div class="section">
      <strong style="color:#3b78ff;">Try saying:</strong><br>
      <code>"What can you do?"</code><br>
      <code>"Transform this invoice JSON into a standard format"</code><br>
      <code>"Show me your status"</code><br>
      <code>"What's in your dead letter queue?"</code><br>
      <code>"How does your healing cycle work?"</code>
    </div>

    <div class="section">
      <strong style="color:#3b78ff;">API</strong><br>
      <code>POST /webhook</code> — send payloads<br>
      <code>GET /admin/status</code> — cell health<br>
      <code>GET /admin/dlq</code> — dead letter queue<br>
      <code>GET /admin/healing</code> — healing cycles<br>
      <code>GET /agent/capabilities</code> — agent discovery<br>
      <code>GET /docs</code> — OpenAPI docs
    </div>

    <div class="section" style="color:#333;font-style:italic;">
      "Be water, my friend." — Bruce Lee
    </div>
  </div>
</div>

<script>
const outputEl = document.getElementById('output');
const inputEl = document.getElementById('input');

inputEl.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') sendMessage();
});

async function sendMessage() {
  const text = inputEl.value.trim();
  if (!text) return;

  addLine('user', '> ' + text);
  inputEl.value = '';
  inputEl.disabled = true;

  const typingEl = addLine('typing', '...');

  try {
    const res = await fetch('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: text }),
    });
    const data = await res.json();
    typingEl.remove();
    addLine('cell', data.reply);
  } catch (err) {
    typingEl.remove();
    addLine('cell', 'error: ' + err.message);
  }

  addLine('sys', '');
  inputEl.disabled = false;
  inputEl.focus();
}

function addLine(cls, text) {
  const div = document.createElement('div');
  div.className = 'line ' + cls;
  div.textContent = text;
  outputEl.appendChild(div);
  outputEl.scrollTop = outputEl.scrollHeight;
  return div;
}

function toggleGuide() {
  const g = document.getElementById('guide');
  g.style.display = g.style.display === 'block' ? 'none' : 'block';
}
</script>
</body>
</html>"""

    return app


app = create_app()
