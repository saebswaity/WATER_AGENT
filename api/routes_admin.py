"""Admin endpoints for monitoring and managing the cell."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from kernel.config import load_dna
from kernel.healing import HealingCycle
from kernel.golden import run_golden_tests
from kernel import dlq

admin_router = APIRouter(tags=["admin"])


@admin_router.get("/status")
async def cell_status():
    """Get cell health and status."""
    from api.app import router_instance

    dna = load_dna()
    stats = router_instance.get_stats() if router_instance else {}
    healer = HealingCycle()
    active_cycle = healer.get_active_cycle()

    return {
        "identity": dna["identity"],
        "stats": stats,
        "dlq_depth": dlq.count_pending(),
        "active_healing_cycle": active_cycle,
    }


@admin_router.get("/dlq")
async def list_dlq(status: str | None = None, limit: int = 100):
    """List dead letter queue entries."""
    return dlq.list_all(status=status, limit=limit)


@admin_router.get("/dlq/{dlq_id}")
async def get_dlq_entry(dlq_id: str):
    entry = dlq.get(dlq_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Not found"})
    return entry


@admin_router.post("/dlq/{dlq_id}/retry")
async def retry_dlq_entry(dlq_id: str):
    """Manually retry a DLQ entry through the router."""
    import json
    from api.app import router_instance

    entry = dlq.get(dlq_id)
    if not entry:
        return JSONResponse(status_code=404, content={"error": "Not found"})

    dlq.mark_reprocessing(dlq_id)
    payload = json.loads(entry["raw_payload"])
    result = router_instance.route(payload)

    if result.status == "success":
        dlq.mark_resolved(dlq_id)
        return {"status": "resolved", "result": result.to_dict()}
    else:
        dlq.mark_pending(dlq_id)
        return {"status": "still_failing", "result": result.to_dict()}


@admin_router.get("/healing")
async def list_healing_cycles(limit: int = 20):
    healer = HealingCycle()
    return healer.list_cycles(limit=limit)


@admin_router.get("/healing/{cycle_id}")
async def get_healing_cycle(cycle_id: str):
    healer = HealingCycle()
    cycle = healer.get_cycle(cycle_id)
    if not cycle:
        return JSONResponse(status_code=404, content={"error": "Not found"})
    return cycle


@admin_router.post("/healing/{cycle_id}/approve")
async def approve_healing(cycle_id: str):
    """Approve a pending healing cycle — promote to DNA."""
    from api.app import router_instance

    healer = HealingCycle()
    result = healer.approve(cycle_id)

    if "error" not in result and router_instance:
        router_instance.reload()

    return result


@admin_router.post("/healing/{cycle_id}/reject")
async def reject_healing(cycle_id: str):
    """Reject a pending healing cycle — discard the lab."""
    healer = HealingCycle()
    return healer.reject(cycle_id)


@admin_router.post("/run-golden-tests")
async def run_tests():
    """Run golden tests on demand."""
    return run_golden_tests()


@admin_router.get("/history")
async def git_history(limit: int = 20):
    """Get git log of DNA changes."""
    import git
    from kernel.config import BASE_DIR

    repo = git.Repo(str(BASE_DIR))
    commits = []
    for commit in repo.iter_commits(max_count=limit):
        commits.append({
            "sha": commit.hexsha[:8],
            "message": commit.message.strip(),
            "author": str(commit.author),
            "date": commit.committed_datetime.isoformat(),
        })
    return commits
