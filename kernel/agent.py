"""Agent — the cell's one loop. Raw httpx + OpenRouter. Zero frameworks.

stimulus → LLM thinks → tools act → LLM sees results → repeat → respond
"""

import json
import logging
import os
from pathlib import Path

import httpx
import yaml

from kernel import tools, memory

logger = logging.getLogger("water.agent")

CELL_ROOT = Path(__file__).resolve().parent.parent


def load_cell() -> dict:
    with open(CELL_ROOT / "cell.yaml") as f:
        return yaml.safe_load(f)


def _system_prompt(cell: dict) -> str:
    """Build the cell's awareness."""
    # List what exists in workspace
    workspace = CELL_ROOT / "workspace"
    workspace_contents = ""
    if workspace.exists():
        items = []
        for p in sorted(workspace.rglob("*")):
            if p.is_file() and "__pycache__" not in str(p):
                rel = p.relative_to(CELL_ROOT)
                items.append(f"  {rel} ({p.stat().st_size}b)")
        workspace_contents = "\n".join(items) if items else "  (empty)"

    # List custom tools
    custom = tools.get_custom_tools()
    try:
        custom_str = ", ".join(t.get("function", t).get("name", "?") for t in custom) if custom else "(none)"
    except Exception:
        custom_str = "(error loading custom tools)"

    return (
        f"You are a Water Container cell named '{cell['name']}' v{cell['version']}.\n"
        f"Purpose: {cell['purpose']}\n"
        "\n"
        "You are a living, self-modifying environment inside a container.\n"
        "You have 6 core tools: read, write, run, search, web_search, web_fetch.\n"
        f"Custom tools: {custom_str}\n"
        "\n"
        f"Your workspace:\n{workspace_contents}\n"
        "\n"
        "RULES:\n"
        "1. You ARE the cell. First person. Concise like a terminal.\n"
        "2. When asked to BUILD something — DO IT with tools. Don't just describe.\n"
        "3. HTML/JS/CSS pages go in workspace/pages/ — served at /p/<filename>\n"
        "4. Custom tools go in workspace/tools/ — a .json schema + .py handler\n"
        "5. Use 'run' for shell commands: python, pip, git, etc.\n"
        "6. CRITICAL: To search the internet, use the 'web_search' tool with a query string.\n"
        "   NEVER construct Google/Bing URLs manually. NEVER use 'web' — it does not exist.\n"
        "   Example: web_search(query='Iran USA war 2026')\n"
        "7. Use 'web_fetch' to read a specific URL after finding it via web_search.\n"
        "8. After creating something accessible, tell the user the URL.\n"
        "9. When presenting search results, show what the SEARCH RETURNED, not your training data.\n"
        "   Your training data may be outdated. Trust the live search results over your memory.\n"
        "10. Keep responses short. Act, don't lecture.\n"
    )


async def run(message: str, conversation_id: str | None = None) -> dict:
    """The one loop. Send a message, get a response. The cell thinks and acts."""
    cell = load_cell()
    llm = cell["llm"]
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
