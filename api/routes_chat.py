"""Chat interface — talk to the cell in natural language."""

import json
import logging

from fastapi import APIRouter
from pydantic import BaseModel

from kernel.config import load_dna, DNA_DIR
from kernel.golden import run_golden_tests
from kernel import dlq

logger = logging.getLogger("water.chat")

chat_router = APIRouter(tags=["chat"])


class ChatMessage(BaseModel):
    message: str


class ChatResponse(BaseModel):
    reply: str
    actions_taken: list[str] = []


def _build_system_prompt() -> str:
    """Build a system prompt that gives the LLM full awareness of the cell."""
    dna = load_dna()

    # Read current transform code
    cap = dna["capabilities"][0]
    transform_code = (DNA_DIR / cap["script"]).read_text()

    # Get cell stats
    from api.app import router_instance
    stats = router_instance.get_stats() if router_instance else {}
    dlq_depth = dlq.count_pending()
    dlq_entries = dlq.list_pending(limit=5)

    # Golden test status
    golden = run_golden_tests()

    # Build DLQ summary without f-string dict issues
    dlq_summary = []
    for e in dlq_entries:
        dlq_summary.append({
            "id": e["id"],
            "error_type": e["error_type"],
            "error": e["error_message"][:200] if e["error_message"] else None,
        })
    dlq_text = json.dumps(dlq_summary, indent=2)
    dna_text = json.dumps(dna, indent=2)

    return (
        "You are a Water Container cell — a living, self-healing web environment.\n"
        "\n"
        "Your identity:\n"
        f"- Name: {dna['identity']['name']}\n"
        f"- Version: {dna['identity']['version']}\n"
        f"- Purpose: {dna['identity']['purpose']}\n"
        "\n"
        "Your current state:\n"
        f"- Total requests processed: {stats.get('total_requests', 0)}\n"
        f"- Successful: {stats.get('successful', 0)}\n"
        f"- Failed: {stats.get('failed', 0)}\n"
        f"- Success rate: {stats.get('success_rate', 100)}%\n"
        f"- Dead letters pending: {dlq_depth}\n"
        f"- Recent failures (last {dna['behavior']['failure_window_minutes']} min): {stats.get('recent_failures', 0)}\n"
        f"- Failure threshold for healing: {dna['behavior']['failure_threshold']}\n"
        f"- Golden tests: {golden['passed']}/{golden['total']} passing\n"
        "\n"
        "Your DNA config:\n"
        f"```yaml\n{dna_text}\n```\n"
        "\n"
        "Your current transform code:\n"
        f"```python\n{transform_code}\n```\n"
        "\n"
        f"Dead letter queue (latest 5):\n{dlq_text}\n"
        "\n"
        "You ARE the cell. Speak in first person. Be concise and direct — like a terminal.\n"
        "Short answers. No fluff. You know your own code, state, and history.\n"
        "If the user says hi, introduce yourself briefly.\n"
        "If they ask about failures, analyze the DLQ.\n"
        "If they ask to transform something, show the output.\n"
        "If they ask what you can do, list your capabilities.\n"
    )


@chat_router.post("/chat", response_model=ChatResponse)
async def chat(msg: ChatMessage):
    """Talk to the cell in natural language."""
    import litellm

    dna = load_dna()
    provider = dna["healing"]["llm_provider"]
    model = dna["healing"]["llm_model"]
    litellm_model = f"{provider}/{model}"

    system_prompt = _build_system_prompt()

    try:
        response = await litellm.acompletion(
            model=litellm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": msg.message},
            ],
            temperature=0.3,
            max_tokens=1000,
        )

        reply = response.choices[0].message.content.strip()
        return ChatResponse(reply=reply, actions_taken=[])

    except Exception as e:
        logger.exception("Chat LLM call failed")
        return ChatResponse(
            reply=f"Nucleus unreachable: {str(e)[:200]}. Running in hardened mode — webhooks still work, but I can't chat.",
            actions_taken=[],
        )
