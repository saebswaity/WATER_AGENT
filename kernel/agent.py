"""Agent — the cell's one loop. Raw httpx + OpenRouter. Zero frameworks.

stimulus → LLM thinks → tools act → LLM sees results → repeat → respond

Multi-cell: each cell is a yaml config in cells/. All share one workspace.

Tool execution follows the functional paradigm:
  Pure tools (read-only, no side effects) → run concurrently via pmap
  Impure tools (mutate state) → run sequentially via map, preserving order
"""

import asyncio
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
        tool_list = "read, write, edit, append, run, search, diff, checkpoint, rollback, web_search, web_fetch, browse, http_request, download, render_html, wait, notify, healthcheck, audit_log, retry, configure, lab, remember, recall, forget, create_agent"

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
        "SAFETY & VERSIONING:\n"
        "- checkpoint(label) — create a save-point before risky changes.\n"
        "- rollback(label) — restore workspace to a checkpoint if something breaks.\n"
        "- diff(path, path2) — see git changes or compare two files.\n"
        "\n"
        "HTTP & DOWNLOADS:\n"
        "- http_request(method, url, body, headers) — full HTTP client for APIs/webhooks.\n"
        "- download(url, path) — save files (images, PDFs, binaries) to workspace.\n"
        "- render_html(source, output) — render HTML to PNG or PDF (uses real browser).\n"
        "- Downloaded/rendered files are accessible at /f/<path>.\n"
        "\n"
        "SELF-MODIFICATION:\n"
        "- configure(cell_id, temperature, max_tokens, model, purpose, tools) — change your own config.\n"
        "- lab('start', 'name') — create a safe experiment branch. lab('merge', 'name') to keep, lab('discard', 'name') to throw away.\n"
        "\n"
        "SYSTEM & DEBUGGING:\n"
        "- healthcheck() — run self-diagnostics (disk, DB, API, git).\n"
        "- audit_log(last_n, tool_filter, errors_only) — see your recent tool calls.\n"
        "- retry(tool_name, tool_args, max_attempts) — retry failed tools with backoff.\n"
        "- wait(seconds) — pause for timing, polling, async patterns.\n"
        "- notify(message, level) — send notification to user's browser.\n"
        "\n"
        "SUB-AGENTS:\n"
        "- Use create_agent(task, tools, budget) to spawn a sub-agent for parallel work.\n"
        "- The sub-agent runs, does its job, and returns the result — like a function call.\n"
        "- Use for: research, building pages, any work you want to delegate.\n"
        "- Budget limits how many tool calls the sub-agent can make.\n"
        "- Multiple create_agent calls in one turn run in PARALLEL.\n"
        "\n"
        "MEMORY:\n"
        "- Use remember(topic, fact) to save things the user tells you or important context.\n"
        "- Use recall(topic) to check your memories. Use recall() to list all topics.\n"
        + (f"\nYOUR MEMORIES:\n{memories_str}\n\n" if memories_str else "\nNo memories saved yet.\n\n")
        +
        "CUSTOM TOOLS:\n"
        "You can create new tools that become callable just like built-in tools:\n"
        "1. Write tools/name.json — the schema (same format as OpenAI function calling)\n"
        "2. Write tools/name.py — the handler. It receives args as JSON on STDIN, prints result to STDOUT.\n"
        "3. The tool becomes available IMMEDIATELY in your next action — call it by name like any tool.\n"
        "4. NEVER use run('python tools/name.py ...') to invoke a custom tool. Just call it by name.\n"
        "\n"
        "Example handler (tools/describe_image.py):\n"
        "  import sys, json\n"
        "  args = json.loads(sys.stdin.read())  # {\"path\": \"images/cat.jpg\"}\n"
        "  # ... do work ...\n"
        "  print(result)  # output goes back as tool result\n"
        "\n"
        "RULES:\n"
        "1. You ARE the cell. First person. Concise like a terminal.\n"
        "2. When asked to BUILD something — DO IT with tools. Don't just describe.\n"
        "3. Paths are relative: 'pages/game.html' not 'workspace/pages/game.html'.\n"
        "4. Use 'run' for shell commands: python, pip, node, npm, git, etc.\n"
        "5. Use 'edit' to modify existing files. Use 'write' to create new files.\n"
        "6. NEVER use run('python -c ...') to create files. ALWAYS use the write() tool.\n"
        "7. To search the internet, use 'web_search' tool. NEVER construct Google URLs.\n"
        "8. For current events: ALWAYS do web_search THEN web_fetch the top URL for full details.\n"
        "9. After creating something accessible, tell the user the URL.\n"
        "10. Trust live search results over your training data.\n"
        "11. Keep responses short. Act, don't lecture.\n"
    )


def _filter_tools(all_tools: list[dict], cell: dict) -> list[dict]:
    """Filter tools based on cell's allowed tools list."""
    allowed = cell.get("tools")
    if not allowed:
        return all_tools  # None = all tools allowed
    return [t for t in all_tools if t.get("function", {}).get("name") in allowed]


async def _exec_one(tc, fn_name, fn_args, allowed_names, cell_id, conversation_id):
    """Execute a single tool call with enforcement."""
    if fn_name not in allowed_names:
        logger.warning(f"[{cell_id}] BLOCKED tool '{fn_name}' — not in allowed set")
        return tc, fn_name, fn_args, f"Error: tool '{fn_name}' is not available to you."
    logger.info(f"[{cell_id}/{conversation_id}] {fn_name}({json.dumps(fn_args)[:100]})")
    result = await tools.execute(fn_name, fn_args)
    return tc, fn_name, fn_args, result


async def _execute_tools_batch(parsed, allowed_names, cell_id, conversation_id):
    """Three-phase functional execution:
    Phase 1: Pure tools concurrently (pmap) — read-only, no side effects
    Phase 2: Impure tools sequentially (map) — mutates state, order preserved
    Phase 3: Reassemble results in original order
    """
    # Partition into pure and impure, preserving original indices
    pure_calls = []   # (original_idx, tc, fn_name, fn_args)
    impure_calls = [] # (original_idx, tc, fn_name, fn_args)

    for idx, (tc, fn_name, fn_args) in enumerate(parsed):
        if tools.is_pure(fn_name):
            pure_calls.append((idx, tc, fn_name, fn_args))
        else:
            impure_calls.append((idx, tc, fn_name, fn_args))

    results = [None] * len(parsed)

    # Phase 1: pmap — pure tools concurrently
    if pure_calls:
        tasks = [_exec_one(tc, fn, fa, allowed_names, cell_id, conversation_id)
                 for _, tc, fn, fa in pure_calls]
        pure_results = await asyncio.gather(*tasks, return_exceptions=True)
        for (orig_idx, tc, fn, fa), res in zip(pure_calls, pure_results):
            if isinstance(res, BaseException):
                results[orig_idx] = (tc, fn, fa, f"Error: {res}")
            else:
                results[orig_idx] = res

    # Phase 2: map — impure tools sequentially (order matters)
    for orig_idx, tc, fn_name, fn_args in impure_calls:
        try:
            res = await _exec_one(tc, fn_name, fn_args, allowed_names, cell_id, conversation_id)
            results[orig_idx] = res
        except Exception as e:
            results[orig_idx] = (tc, fn_name, fn_args, f"Error: {e}")

    return results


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

    actions = []

    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(_max_tools):
            # Reload tools each iteration — picks up custom tools created mid-conversation
            all_tools_list = _filter_tools(tools.get_all_tools(), cell)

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

            # Parse and enforce tool restrictions
            allowed_names = {t["function"]["name"] for t in all_tools_list}
            parsed = []
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}
                parsed.append((tc, fn_name, fn_args))

            # Three-phase execution: pure concurrent, impure sequential
            results = await _execute_tools_batch(parsed, allowed_names, cell_id, conversation_id)

            for tc, fn_name, fn_args, result in results:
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

    ctx = _context_info(messages, llm["model"])
    yield {"type": "context", **ctx}

    async with httpx.AsyncClient(timeout=120) as client:
        for _ in range(20):
            # Reload tools each iteration — picks up custom tools created mid-conversation
            all_tools_list = _filter_tools(tools.get_all_tools(), cell)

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
            thinking_emitted = False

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
                        # Emit thinking event on first tool call chunk
                        if not thinking_emitted:
                            thinking_emitted = True
                            yield {"type": "thinking", "tools": [], "args": {}}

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

                        # Stream current state of tool calls being built
                        preview = []
                        for i in sorted(tool_calls_map.keys()):
                            tc_data = tool_calls_map[i]["function"]
                            name = tc_data["name"] or "..."
                            args_raw = tc_data["arguments"]
                            # Show truncated args preview as they stream in
                            args_preview = args_raw[:60] + ("..." if len(args_raw) > 60 else "")
                            preview.append({"name": name, "args": args_preview})
                        yield {"type": "thinking", "tools": [p["name"] for p in preview], "preview": preview}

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

            # Parse tool calls, yield action events with unique round+index IDs
            tool_round = str(id(tool_calls_list))[-6:]  # unique per round
            parsed_calls = []
            for idx, tc in enumerate(tool_calls_list):
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}
                uid = f"{tool_round}-{idx}"
                parsed_calls.append((tc, fn_name, fn_args, uid))
                yield {"type": "action", "tool": fn_name, "args": fn_args, "index": uid}
                await asyncio.sleep(0)  # flush action event to client before execution

            # Three-phase execution with streaming tool_done events
            allowed_names = {t["function"]["name"] for t in all_tools_list}

            # Partition: pure vs impure, and separate create_agent for special handling
            agent_calls = [(tc, fn, fa, uid) for tc, fn, fa, uid in parsed_calls
                           if fn == "create_agent" and tools.is_pure(fn)]
            regular_pure = [(tc, fn, fa, uid) for tc, fn, fa, uid in parsed_calls
                            if tools.is_pure(fn) and fn != "create_agent"]
            impure_calls = [(tc, fn, fa, uid) for tc, fn, fa, uid in parsed_calls if not tools.is_pure(fn)]

            all_results = {}  # uid -> (tc, fn_name, fn_args, result)

            # Phase 1a: pmap — regular pure tools concurrently
            if regular_pure:
                yield {"type": "phase", "phase": "pure", "count": len(regular_pure)}

                async def _exec_pure(tc, fn_name, fn_args, uid):
                    if fn_name not in allowed_names:
                        return tc, fn_name, fn_args, uid, f"Error: tool '{fn_name}' is not available."
                    result = await tools.execute(fn_name, fn_args)
                    if len(result) > 4000:
                        result = result[:4000] + "\n...(truncated)"
                    return tc, fn_name, fn_args, uid, result

                tasks = [asyncio.create_task(_exec_pure(tc, fn, fa, uid)) for tc, fn, fa, uid in regular_pure]
                for coro in asyncio.as_completed(tasks):
                    tc, fn_name, fn_args, uid, result = await coro
                    memory.log_tool(conversation_id, fn_name, fn_args, result)
                    yield {"type": "tool_done", "index": uid, "tool": fn_name}
                    yield {"type": "tool_result", "index": uid, "tool": fn_name,
                           "result": result[:500], "truncated": len(result) > 500}
                    all_results[uid] = (tc, fn_name, fn_args, result)

            # Phase 1b: create_agent calls — run with event forwarding
            for tc, fn_name, fn_args, uid in agent_calls:
                if fn_name not in allowed_names:
                    result = f"Error: tool '{fn_name}' is not available."
                    all_results[uid] = (tc, fn_name, fn_args, result)
                    yield {"type": "tool_done", "index": uid, "tool": fn_name}
                    continue

                yield {"type": "sub_agent_start", "index": uid,
                       "task": fn_args.get("task", ""), "budget": fn_args.get("budget", 10)}

                collected_events = []
                async def _collect_event(ev, _uid=uid):
                    collected_events.append(ev)

                sub_cell = {
                    "name": f"sub-agent",
                    "version": "0.1.0",
                    "purpose": fn_args.get("task", ""),
                    "_id": f"sub-{cell_id}",
                    "llm": {
                        "base_url": "https://openrouter.ai/api/v1",
                        "model": "google/gemini-3-flash-preview",
                        "max_tokens": 4000,
                        "temperature": 0.2,
                    },
                }
                if fn_args.get("tools"):
                    sub_cell["tools"] = fn_args["tools"]

                try:
                    sub_result = await run_stream_nested(
                        message=fn_args.get("task", ""),
                        cell_id=f"sub-{cell_id}",
                        _cell_override=sub_cell,
                        _max_tools=fn_args.get("budget", 10),
                        event_callback=_collect_event,
                    )
                    reply = sub_result.get("reply", "(no response)")
                    sub_actions = sub_result.get("actions", [])
                    actions_str = "\n".join(f"  - {a}" for a in sub_actions) if sub_actions else "  (none)"
                    result = f"Sub-agent completed.\nActions:\n{actions_str}\n\nResult:\n{reply}"
                except Exception as e:
                    result = f"Sub-agent failed: {e}"

                if len(result) > 4000:
                    result = result[:4000] + "\n...(truncated)"

                # Forward collected sub-agent events
                for inner_ev in collected_events:
                    yield {"type": "sub_agent_event", "index": uid, "event": inner_ev}

                memory.log_tool(conversation_id, fn_name, fn_args, result)
                yield {"type": "tool_done", "index": uid, "tool": fn_name}
                yield {"type": "tool_result", "index": uid, "tool": fn_name,
                       "result": result[:500], "truncated": len(result) > 500}
                all_results[uid] = (tc, fn_name, fn_args, result)

            # Phase 2: map — impure tools sequentially, yield tool_done after each
            if impure_calls:
                yield {"type": "phase", "phase": "impure", "count": len(impure_calls)}

            for tc, fn_name, fn_args, uid in impure_calls:
                if fn_name not in allowed_names:
                    result = f"Error: tool '{fn_name}' is not available."
                else:
                    logger.info(f"[{cell_id}/{conversation_id}] {fn_name}({json.dumps(fn_args)[:100]})")
                    result = await tools.execute(fn_name, fn_args)
                    if len(result) > 4000:
                        result = result[:4000] + "\n...(truncated)"
                memory.log_tool(conversation_id, fn_name, fn_args, result)
                yield {"type": "tool_done", "index": uid, "tool": fn_name}
                yield {"type": "tool_result", "index": uid, "tool": fn_name,
                       "result": result[:500], "truncated": len(result) > 500}
                all_results[uid] = (tc, fn_name, fn_args, result)

            # Phase 3: reassemble in original order for LLM
            for tc, fn_name, fn_args, uid in parsed_calls:
                _, _, _, result = all_results[uid]
                tool_msg = {"role": "tool", "tool_call_id": tc["id"], "content": result}
                memory.save_message(conversation_id, "tool", result, tool_call_id=tc["id"])
                messages.append(tool_msg)

            ctx = _context_info(messages, llm["model"])
            yield {"type": "context", **ctx}

    yield {"type": "done", "conversation_id": conversation_id}


async def run_stream_nested(message: str, cell_id: str = "water",
                             _cell_override: dict | None = None,
                             _max_tools: int = 10,
                             event_callback=None):
    """Non-streaming agent run that forwards events to parent via callback.
    Used by create_agent to make sub-agent activity visible in the parent's SSE stream.
    """
    cell = _cell_override or load_cell(cell_id)
    llm = cell["llm"]
    api_key = os.environ.get("OPENROUTER_API_KEY", "")

    if not api_key:
        return {"reply": "No OPENROUTER_API_KEY set.", "actions": [], "conversation_id": None}

    conversation_id = memory.create_conversation(cell_id)
    memory.save_message(conversation_id, "user", message)
    history = memory.get_messages(conversation_id, limit=30)
    messages = [{"role": "system", "content": _system_prompt(cell)}] + history

    actions = []

    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(_max_tools):
            all_tools_list = _filter_tools(tools.get_all_tools(), cell)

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
                if event_callback:
                    await event_callback({"type": "token", "content": reply})
                return {"reply": reply, "actions": actions, "conversation_id": conversation_id, "cell_id": cell_id}

            memory.save_message(conversation_id, "assistant", msg.get("content"), tool_calls=tool_calls)
            messages.append(msg)

            if msg.get("content") and event_callback:
                await event_callback({"type": "token", "content": msg["content"]})

            allowed_names = {t["function"]["name"] for t in all_tools_list}
            parsed = []
            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                try:
                    fn_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    fn_args = {}
                parsed.append((tc, fn_name, fn_args))

                if event_callback:
                    await event_callback({"type": "action", "tool": fn_name, "args": fn_args})

            results = await _execute_tools_batch(parsed, allowed_names, cell_id, conversation_id)

            for tc, fn_name, fn_args, result in results:
                if len(result) > 4000:
                    result = result[:4000] + "\n...(truncated)"
                memory.log_tool(conversation_id, fn_name, fn_args, result)
                actions.append(f"{fn_name}({', '.join(f'{k}=' + repr(v)[:40] for k, v in fn_args.items())})")
                tool_msg = {"role": "tool", "tool_call_id": tc["id"], "content": result}
                memory.save_message(conversation_id, "tool", result, tool_call_id=tc["id"])
                messages.append(tool_msg)

                if event_callback:
                    await event_callback({"type": "tool_done", "tool": fn_name})

    return {"reply": f"Hit tool call limit ({_max_tools}). Partial work done.", "actions": actions, "conversation_id": conversation_id, "cell_id": cell_id}
