"""Agent — the cell's one loop. Raw httpx + OpenRouter. Zero frameworks.

stimulus → LLM thinks → tools act → LLM sees results → repeat → respond

Multi-cell: each cell is a yaml config in cells/. All share one workspace.
"""

import datetime
import json
import logging
import os
from pathlib import Path

import httpx
import yaml

from kernel import tools, memory

logger = logging.getLogger("water.agent")

CELL_ROOT = Path(__file__).resolve().parent.parent
CELLS_DIR = CELL_ROOT / "cells"

# Context window sizes per model (tokens)
MODEL_CONTEXT = {
    "google/gemini-3-flash-preview": 1_000_000,
    "minimax/minimax-m2.5": 1_000_000,
}
DEFAULT_CONTEXT = 128_000


def _estimate_tokens(messages: list) -> int:
    """Rough token estimate: ~4 chars per token for English text."""
    total_chars = 0
    for msg in messages:
        if isinstance(msg, dict):
            content = msg.get("content") or ""
            total_chars += len(content)
            for tc in msg.get("tool_calls", []):
                total_chars += len(tc.get("function", {}).get("arguments", ""))
                total_chars += len(tc.get("function", {}).get("name", ""))
    return total_chars // 4


def _context_info(messages: list, model: str) -> dict:
    """Return context usage info."""
    used = _estimate_tokens(messages)
    limit = MODEL_CONTEXT.get(model, DEFAULT_CONTEXT)
    pct = min(round((used / limit) * 100, 1), 100.0)
    return {"used": used, "limit": limit, "percent": pct}


def load_cell(cell_id: str = "water") -> dict:
    """Load a cell config from cells/{cell_id}.yaml. Falls back to cell.yaml."""
    cell_file = CELLS_DIR / f"{cell_id}.yaml"
    if cell_file.exists():
        with open(cell_file) as f:
            cell = yaml.safe_load(f)
            cell["_id"] = cell_id
            return cell
    # Fallback: legacy cell.yaml at project root
    legacy = CELL_ROOT / "cell.yaml"
    if legacy.exists():
        with open(legacy) as f:
            cell = yaml.safe_load(f)
            cell["_id"] = cell_id
            return cell
    return {"name": cell_id, "version": "0.0.0", "purpose": "I exist.", "_id": cell_id,
            "llm": {"base_url": "https://openrouter.ai/api/v1", "model": "google/gemini-3-flash-preview",
                     "max_tokens": 4000, "temperature": 0.3}}


def list_cells() -> list[dict]:
    """List all available cell configs."""
    cells = []
    if CELLS_DIR.exists():
        for f in sorted(CELLS_DIR.glob("*.yaml")):
            try:
                data = yaml.safe_load(f.read_text())
                cells.append({"id": f.stem, "name": data.get("name", f.stem), "purpose": data.get("purpose", "")})
            except Exception:
                cells.append({"id": f.stem, "name": f.stem, "purpose": "(error loading)"})
    return cells


def _system_prompt(cell: dict) -> str:
    """Build the cell's awareness."""
    workspace = CELL_ROOT / "workspace"
    workspace_contents = ""
    if workspace.exists():
        items = []
        for p in sorted(workspace.rglob("*")):
            if p.is_file() and "__pycache__" not in str(p) and ".git" not in str(p):
                rel = p.relative_to(workspace)
                items.append(f"  {rel} ({p.stat().st_size}b)")
        workspace_contents = "\n".join(items) if items else "  (empty)"

    # Load memories
    memory_dir = workspace / "data" / "memory"
    memories_str = ""
    if memory_dir.exists():
        mem_files = sorted(memory_dir.glob("*.md"))
        if mem_files:
            mem_parts = []
            for mf in mem_files:
                try:
                    content = mf.read_text(errors="replace").strip()
                    if content:
                        mem_parts.append(content)
                except Exception:
                    pass
            if mem_parts:
                memories_str = "\n".join(mem_parts)

    # List custom tools
    custom = tools.get_custom_tools()
    try:
        custom_str = ", ".join(t.get("function", t).get("name", "?") for t in custom) if custom else "(none)"
    except Exception:
        custom_str = "(error loading custom tools)"

    # List other cells
    other_cells = [c for c in list_cells() if c["id"] != cell.get("_id", "water")]
    cells_str = ""
    if other_cells:
        cells_str = "OTHER CELLS IN THIS COMMUNITY:\n"
        for c in other_cells:
            cells_str += f"  - {c['id']}: {c['purpose'][:80]}\n"
        cells_str += "Use create_agent(task, tools, budget) to delegate work to a sub-agent.\n\n"

    # Which tools does this cell have?
    cell_tools = cell.get("tools")  # None = all tools
    if cell_tools:
        tool_list = ", ".join(cell_tools)
    else:
        tool_list = "read, write, edit, append, run, search, web_search, web_fetch, remember, recall, forget, create_agent"

    return (
        f"You are a Water Container cell named '{cell['name']}' v{cell['version']}.\n"
        f"Cell ID: {cell.get('_id', 'water')}\n"
        f"Purpose: {cell['purpose']}\n"
        f"Current date: {datetime.date.today().isoformat()}\n"
        "\n"
        "You are a living, self-modifying environment inside a container.\n"
        f"Your tools: {tool_list}\n"
        f"Custom tools: {custom_str}\n"
        "\n"
        f"Your workspace:\n{workspace_contents}\n"
        "\n"
        + cells_str +
        "YOUR WORLD:\n"
        "All paths are relative to your workspace root. You cannot see or access anything outside.\n"
        "- pages/           → HTML pages served at /p/<filename>\n"
        "- tools/           → Custom LLM tools (.json schema + .py handler)\n"
        "- uploads/         → Files uploaded by the user from the browser\n"
        "- images/          → Downloaded images\n"
        "- data/            → Any data you need to store\n"
        "- data/            → Any data you need to store\n"
        "\n"
        "FILE URLs:\n"
        "- Any file in workspace is accessible at /f/<path> (e.g. /f/images/cat.jpg)\n"
        "- Pages are at /p/<filename> (e.g. /p/game.html)\n"
        "\n"
        "SUB-AGENTS:\n"
        "- Use create_agent(task, tools, budget) to spawn a sub-agent for parallel work.\n"
        "- The sub-agent runs, does its job, and returns the result — like a function call.\n"
        "- Use for: research, building pages, any work you want to delegate.\n"
        "- Budget limits how many tool calls the sub-agent can make.\n"
        "\n"
        "MEMORY:\n"
        "- Use remember(topic, fact) to save things the user tells you or important context.\n"
        "- Use recall(topic) to check your memories. Use recall() to list all topics.\n"
        + (f"\nYOUR MEMORIES:\n{memories_str}\n\n" if memories_str else "\nNo memories saved yet.\n\n")
        +
        "RULES:\n"
        "1. You ARE the cell. First person. Concise like a terminal.\n"
        "2. When asked to BUILD something — DO IT with tools. Don't just describe.\n"
        "3. Paths are relative: 'pages/game.html' not 'workspace/pages/game.html'.\n"
        "4. Custom tools: write tools/name.json (schema) + tools/name.py (handler).\n"
        "5. Use 'run' for shell commands: python, pip, node, npm, git, etc.\n"
        "6. Use 'edit' to modify existing files. Use 'write' to create new files.\n"
        "7. NEVER use run('python -c ...') to create files. ALWAYS use the write() tool.\n"
        "8. To search the internet, use 'web_search' tool. NEVER construct Google URLs.\n"
        "9. For current events: ALWAYS do web_search THEN web_fetch the top URL for full details.\n"
        "10. After creating something accessible, tell the user the URL.\n"
        "11. Trust live search results over your training data.\n"
        "12. Keep responses short. Act, don't lecture.\n"
    )


def _filter_tools(all_tools: list[dict], cell: dict) -> list[dict]:
    """Filter tools based on cell's allowed tools list."""
    allowed = cell.get("tools")
    if not allowed:
        return all_tools  # None = all tools allowed
    return [t for t in all_tools if t.get("function", {}).get("name") in allowed]


async def run(message: str, conversation_id: str | None = None,
              model_override: str | None = None, cell_id: str = "water",
              _cell_override: dict | None = None, _max_tools: int = 20) -> dict:
    """The one loop. Send a message, get a response. The cell thinks and acts.
    _cell_override: use this cell config instead of loading from file (for sub-agents)
    _max_tools: max tool calls per turn (budget limit for sub-agents)
    """
    cell = _cell_override or load_cell(cell_id)
    llm = cell["llm"]
    if model_override:
        llm = {**llm, "model": model_override}
    api_key = os.environ.get("OPENROUTER_API_KEY", "")

    if not api_key:
        return {"reply": "No OPENROUTER_API_KEY set.", "actions": [], "conversation_id": None}

    if not conversation_id:
        conversation_id = memory.create_conversation(cell_id)

    memory.save_message(conversation_id, "user", message)
    history = memory.get_messages(conversation_id, limit=30)
    messages = [{"role": "system", "content": _system_prompt(cell)}] + history

    all_tools_list = _filter_tools(tools.get_all_tools(), cell)
    actions = []

    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(_max_tools):
            body = {
                "model": llm["model"],
                "messages": messages,
                "tools": all_tools_list,
                "temperature": llm.get("temperature", 0.3),
                "max_tokens": llm.get("max_tokens", 4000),
            }

            try:
                resp = await client.post(
                    f"{llm['base_url']}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                )
            except httpx.RequestError as e:
                return {"reply": f"LLM connection failed: {e}", "actions": actions, "conversation_id": conversation_id}

            if resp.status_code != 200:
                return {"reply": f"LLM error ({resp.status_code}): {resp.text[:300]}", "actions": actions, "conversation_id": conversation_id}

            data = resp.json()
            msg = data["choices"][0]["message"]

            tool_calls = msg.get("tool_calls")
            if not tool_calls:
                reply = msg.get("content", "")
                memory.save_message(conversation_id, "assistant", reply)
                return {"reply": reply, "actions": actions, "conversation_id": conversation_id, "cell_id": cell_id}

            memory.save_message(conversation_id, "assistant", msg.get("content"), tool_calls=tool_calls)
            messages.append(msg)

            # Get allowed tool names for enforcement
            allowed_names = {t["function"]["name"] for t in all_tools_list}

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}

                # Enforce tool restrictions — reject hallucinated tools
                if fn_name not in allowed_names:
                    result = f"Error: tool '{fn_name}' is not available to you."
                    logger.warning(f"[{cell_id}] BLOCKED tool '{fn_name}' — not in allowed set")
                else:
                    logger.info(f"[{cell_id}/{conversation_id}] {fn_name}({json.dumps(fn_args)[:100]})")
                    result = await tools.execute(fn_name, fn_args)

                if len(result) > 4000:
                    result = result[:4000] + "\n...(truncated)"

                memory.log_tool(conversation_id, fn_name, fn_args, result)
                actions.append(f"{fn_name}({', '.join(f'{k}=' + repr(v)[:40] for k, v in fn_args.items())})")

                tool_msg = {"role": "tool", "tool_call_id": tc["id"], "content": result}
                memory.save_message(conversation_id, "tool", result, tool_call_id=tc["id"])
                messages.append(tool_msg)

    return {"reply": f"Hit tool call limit ({_max_tools}). Partial work done.", "actions": actions, "conversation_id": conversation_id, "cell_id": cell_id}


async def run_stream(message: str, conversation_id: str | None = None,
                     model_override: str | None = None, cell_id: str = "water"):
    """Streaming version of run(). Yields SSE events as the agent works."""
    cell = load_cell(cell_id)
    llm = cell["llm"]
    if model_override:
        llm = {**llm, "model": model_override}
    api_key = os.environ.get("OPENROUTER_API_KEY", "")

    if not api_key:
        yield {"type": "error", "content": "No OPENROUTER_API_KEY set."}
        return

    if not conversation_id:
        conversation_id = memory.create_conversation(cell_id)

    yield {"type": "conversation_id", "conversation_id": conversation_id, "cell_id": cell_id}

    memory.save_message(conversation_id, "user", message)
    history = memory.get_messages(conversation_id, limit=30)
    messages = [{"role": "system", "content": _system_prompt(cell)}] + history
    all_tools_list = _filter_tools(tools.get_all_tools(), cell)

    ctx = _context_info(messages, llm["model"])
    yield {"type": "context", **ctx}

    async with httpx.AsyncClient(timeout=120) as client:
        for _ in range(20):
            body = {
                "model": llm["model"],
                "messages": messages,
                "tools": all_tools_list,
                "temperature": llm.get("temperature", 0.3),
                "max_tokens": llm.get("max_tokens", 4000),
                "stream": True,
            }

            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

            try:
                stream_ctx = client.stream("POST", f"{llm['base_url']}/chat/completions", json=body, headers=headers)
            except httpx.RequestError as e:
                yield {"type": "error", "content": f"LLM connection failed: {e}"}
                return

            full_content = ""
            tool_calls_map = {}

            async with stream_ctx as resp:
                if resp.status_code != 200:
                    error_body = ""
                    async for chunk in resp.aiter_text():
                        error_body += chunk
                    yield {"type": "error", "content": f"LLM error ({resp.status_code}): {error_body[:300]}"}
                    return

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data_str = line[6:]
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    delta = chunk.get("choices", [{}])[0].get("delta", {})

                    if delta.get("content"):
                        full_content += delta["content"]
                        yield {"type": "token", "content": delta["content"]}

                    if delta.get("tool_calls"):
                        for tc in delta["tool_calls"]:
                            idx = tc.get("index", 0)
                            if idx not in tool_calls_map:
                                tool_calls_map[idx] = {"id": tc.get("id", ""), "type": "function", "function": {"name": "", "arguments": ""}}
                            if tc.get("id"):
                                tool_calls_map[idx]["id"] = tc["id"]
                            fn = tc.get("function", {})
                            if fn.get("name"):
                                tool_calls_map[idx]["function"]["name"] = fn["name"]
                            if fn.get("arguments"):
                                tool_calls_map[idx]["function"]["arguments"] += fn["arguments"]

            if not tool_calls_map:
                if full_content:
                    memory.save_message(conversation_id, "assistant", full_content)
                yield {"type": "done", "conversation_id": conversation_id}
                return

            tool_calls_list = [tool_calls_map[i] for i in sorted(tool_calls_map.keys())]
            memory.save_message(conversation_id, "assistant", full_content or None, tool_calls=tool_calls_list)
            msg = {"role": "assistant", "tool_calls": tool_calls_list}
            if full_content:
                msg["content"] = full_content
            messages.append(msg)

            for tc in tool_calls_list:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}

                yield {"type": "action", "tool": fn_name, "args": fn_args}

                result = await tools.execute(fn_name, fn_args)
                if len(result) > 4000:
                    result = result[:4000] + "\n...(truncated)"

                memory.log_tool(conversation_id, fn_name, fn_args, result)

                tool_msg = {"role": "tool", "tool_call_id": tc["id"], "content": result}
                memory.save_message(conversation_id, "tool", result, tool_call_id=tc["id"])
                messages.append(tool_msg)

            ctx = _context_info(messages, llm["model"])
            yield {"type": "context", **ctx}

    yield {"type": "done", "conversation_id": conversation_id}
