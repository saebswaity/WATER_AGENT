"""Webhook endpoint — the main entry point for vendor payloads."""

from fastapi import APIRouter, Request, Header
from fastapi.responses import JSONResponse

webhook_router = APIRouter(tags=["webhook"])


@webhook_router.post("/webhook")
async def receive_webhook(
    request: Request,
    x_api_key: str | None = Header(None),
):
    """Receive a vendor webhook payload and route it through the pipeline."""
    from api.app import router_instance

    if router_instance is None:
        return JSONResponse(status_code=503, content={"error": "Cell not initialized"})

    try:
        payload = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Invalid JSON"})

    result = router_instance.route(payload, api_key=x_api_key)

    if result.status == "success":
        return JSONResponse(status_code=200, content=result.to_dict())
    elif result.status == "auth_error":
        return JSONResponse(status_code=401, content=result.to_dict())
    elif result.status in ("transform_error", "validation_error"):
        return JSONResponse(status_code=422, content=result.to_dict())
    elif result.status == "forwarding_error":
        return JSONResponse(status_code=502, content=result.to_dict())
    else:
        return JSONResponse(status_code=500, content=result.to_dict())
