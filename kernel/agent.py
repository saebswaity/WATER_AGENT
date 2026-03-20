"""Agent — the cell's one loop. Raw httpx + OpenRouter. Zero frameworks.

stimulus → LLM thinks → tools act → LLM sees results → repeat → respond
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
            # Count tool call arguments too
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


def load_cell() -> dict:
    with open(CELL_ROOT / "cell.yaml") as f:
        return yaml.safe_load(f)


def _system_prompt(cell: dict) -> str:
    """Build the cell's awareness."""
    # List what exists in workspace (the cell's entire world)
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

    return (
        f"You are a Water Container cell named '{cell['name']}' v{cell['version']}.\n"
        f"Purpose: {cell['purpose']}\n"
        f"Current date: {datetime.date.today().isoformat()}\n"
        "\n"
        "You are a living, self-modifying environment inside a container.\n"
        "You have 11 core tools: read, write, edit, append, run, search, web_search, web_fetch, remember, recall, forget.\n"
        f"Custom tools: {custom_str}\n"
        "\n"
        f"Your workspace:\n{workspace_contents}\n"
        "\n"
        "YOUR WORLD:\n"
        "All paths are relative to your workspace root. You cannot see or access anything outside.\n"
        "- pages/           → HTML pages served at /p/<filename>\n"
        "- tools/           → Custom LLM tools (.json schema + .py handler)\n"
        "- sidecar/main.py  → Your own backend server (auto-started, proxied at /x/*)\n"
        "- uploads/         → Files uploaded by the user from the browser\n"
        "- images/          → Downloaded images\n"
        "- data/            → Any data you need to store\n"
        "\n"
        "FILE URLs:\n"
        "- Any file in workspace is accessible at /f/<path> (e.g. /f/images/cat.jpg, /f/uploads/doc.pdf)\n"
        "- Pages are at /p/<filename> (e.g. /p/game.html)\n"
        "- When you download or create images/files, tell the user the /f/ URL so they can view them.\n"
        "\n"
        "The chat UI is managed by the kernel. You CANNOT see or modify it.\n"
        "If you need a custom UI, build it as a page in pages/ and tell the user the URL.\n"
        "\n"
        "MEMORY:\n"
        "- Use remember(topic, fact) to save things the user tells you or important context.\n"
        "- Use recall(topic) to check your memories. Use recall() to list all topics.\n"
        "- Proactively remember: user name, preferences, project details, important decisions.\n"
        "- At the start of a new conversation, recall your memories to greet the user personally.\n"
        + (f"\nYOUR MEMORIES:\n{memories_str}\n\n" if memories_str else "\nNo memories saved yet.\n\n")
        +
        "SIDECAR: Write a FastAPI server at sidecar/main.py on port 8001.\n"
        "The kernel proxies /x/* to it. Example: /x/api/data → your sidecar.\n"
        "\n"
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
        "   Search snippets may be stale. The actual page content is more reliable.\n"
        "10. After creating something accessible, tell the user the URL.\n"
        "11. Trust live search results over your training data.\n"
        "12. Keep responses short. Act, don't lecture.\n"
        "13. Node.js and npm are available for React, Vite, etc.\n"
    )


async def run(message: str, conversation_id: str | None = None, model_override: str | None = None) -> dict:
    """The one loop. Send a message, get a response. The cell thinks and acts."""
    cell = load_cell()
    llm = cell["llm"]
    if model_override:
        llm = {**llm, "model": model_override}
    api_key = os.environ.get("OPENROUTER_API_KEY", "")

    if not api_key:
        return {"reply": "No OPENROUTER_API_KEY set. I can't think without my nucleus.", "actions": [], "conversation_id": None}

    # Create or resume conversation
    if not conversation_id:
        conversation_id = memory.create_conversation()

    # Save user message
    memory.save_message(conversation_id, "user", message)

    # Build messages: system + history
    history = memory.get_messages(conversation_id, limit=30)
    messages = [{"role": "system", "content": _system_prompt(cell)}] + history

    all_tools = tools.get_all_tools()
    actions = []

    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(20):  # max 20 tool calls per turn
            # Call LLM
            body = {
                "model": llm["model"],
                "messages": messages,
                "tools": all_tools,
                "temperature": llm.get("temperature", 0.3),
                "max_tokens": llm.get("max_tokens", 4000),
            }

            try:
                resp = await client.post(
                    f"{llm['base_url']}/chat/completions",
                    json=body,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                )
            except httpx.RequestError as e:
                return {"reply": f"LLM connection failed: {e}", "actions": actions, "conversation_id": conversation_id}

            if resp.status_code != 200:
                err = resp.text[:300]
                return {"reply": f"LLM error ({resp.status_code}): {err}", "actions": actions, "conversation_id": conversation_id}

            data = resp.json()
            choice = data["choices"][0]
            msg = choice["message"]

            # No tool calls → final response
            tool_calls = msg.get("tool_calls")
            if not tool_calls:
                reply = msg.get("content", "")
                memory.save_message(conversation_id, "assistant", reply)
                return {"reply": reply, "actions": actions, "conversation_id": conversation_id}

            # Process tool calls
            # Save assistant message with tool calls
            memory.save_message(conversation_id, "assistant", msg.get("content"), tool_calls=tool_calls)
            messages.append(msg)

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}

                logger.info(f"[{conversation_id}] {fn_name}({json.dumps(fn_args)[:100]})")

                # Execute
                result = await tools.execute(fn_name, fn_args)

                # Truncate
                if len(result) > 4000:
                    result = result[:4000] + "\n...(truncated)"

                # Log
                memory.log_tool(conversation_id, fn_name, fn_args, result)
                actions.append(f"{fn_name}({', '.join(f'{k}=' + repr(v)[:40] for k, v in fn_args.items())})")

                # Add tool result to messages
                tool_msg = {"role": "tool", "tool_call_id": tc["id"], "content": result}
                memory.save_message(conversation_id, "tool", result, tool_call_id=tc["id"])
                messages.append(tool_msg)

    return {"reply": "Hit tool call limit (20). Partial work done.", "actions": actions, "conversation_id": conversation_id}


async def run_stream(message: str, conversation_id: str | None = None, model_override: str | None = None):
    """Streaming version of run(). Yields SSE events as the agent works."""
    cell = load_cell()
    llm = cell["llm"]
    if model_override:
        llm = {**llm, "model": model_override}
    api_key = os.environ.get("OPENROUTER_API_KEY", "")

    if not api_key:
        yield {"type": "error", "content": "No OPENROUTER_API_KEY set."}
        return

    if not conversation_id:
        conversation_id = memory.create_conversation()

    yield {"type": "conversation_id", "conversation_id": conversation_id}

    memory.save_message(conversation_id, "user", message)
    history = memory.get_messages(conversation_id, limit=30)
    messages = [{"role": "system", "content": _system_prompt(cell)}] + history
    all_tools = tools.get_all_tools()

    # Send context usage info
    ctx = _context_info(messages, llm["model"])
    yield {"type": "context", **ctx}

    async with httpx.AsyncClient(timeout=120) as client:
        for _ in range(20):
            body = {
                "model": llm["model"],
                "messages": messages,
                "tools": all_tools,
                "temperature": llm.get("temperature", 0.3),
                "max_tokens": llm.get("max_tokens", 4000),
                "stream": True,
            }

            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }

            # Use client.stream() for TRUE token-by-token streaming
            try:
                stream_ctx = client.stream(
                    "POST",
                    f"{llm['base_url']}/chat/completions",
                    json=body,
                    headers=headers,
                )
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

                    # Stream text tokens
                    if delta.get("content"):
                        full_content += delta["content"]
                        yield {"type": "token", "content": delta["content"]}

                    # Accumulate tool calls
                    if delta.get("tool_calls"):
                        for tc in delta["tool_calls"]:
                            idx = tc.get("index", 0)
                            if idx not in tool_calls_map:
                                tool_calls_map[idx] = {
                                    "id": tc.get("id", ""),
                                    "type": "function",
                                    "function": {"name": "", "arguments": ""},
                                }
                            if tc.get("id"):
                                tool_calls_map[idx]["id"] = tc["id"]
                            fn = tc.get("function", {})
                            if fn.get("name"):
                                tool_calls_map[idx]["function"]["name"] = fn["name"]
                            if fn.get("arguments"):
                                tool_calls_map[idx]["function"]["arguments"] += fn["arguments"]

            # No tool calls → done
            if not tool_calls_map:
                if full_content:
                    memory.save_message(conversation_id, "assistant", full_content)
                yield {"type": "done", "conversation_id": conversation_id}
                return

            # Process tool calls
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

            # Update context usage after tool calls
            ctx = _context_info(messages, llm["model"])
            yield {"type": "context", **ctx}

    yield {"type": "done", "conversation_id": conversation_id}
