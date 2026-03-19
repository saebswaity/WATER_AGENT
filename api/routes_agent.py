"""Agent interface — structured protocol for AI agents."""

import json
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from kernel.config import load_dna

agent_router = APIRouter(tags=["agent"])


@agent_router.get("/capabilities")
async def list_capabilities():
    """Discover this cell's capabilities (MCP-lite)."""
    dna = load_dna()
    return {
        "cell": dna["identity"],
        "capabilities": [
            {
                "name": cap["name"],
                "hardened": cap.get("hardened", False),
                "input_schema": cap.get("input_schema"),
                "output_schema": cap.get("output_schema"),
            }
            for cap in dna.get("capabilities", [])
        ],
        "protocol": "water-container/v1",
    }


@agent_router.post("/invoke/{capability_name}")
async def invoke_capability(capability_name: str, request: Request):
    """Invoke a specific capability with structured input/output."""
    from api.app import router_instance

    if router_instance is None:
        return JSONResponse(status_code=503, content={"error": "Cell not initialized"})

    dna = load_dna()
    cap = None
    for c in dna.get("capabilities", []):
        if c["name"] == capability_name:
            cap = c
            break

    if not cap:
        return JSONResponse(
            status_code=404,
            content={"error": f"Capability '{capability_name}' not found"},
        )

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Invalid JSON"})

    result = router_instance.route(payload)

    return {
        "capability": capability_name,
        "status": result.status,
        "output": result.transform_output,
        "request_id": result.request_id,
        "anomalies": result.anomalies,
    }
