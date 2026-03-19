"""FastAPI application factory for the Water Container."""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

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

    app.include_router(webhook_router)
    app.include_router(admin_router, prefix="/admin")
    app.include_router(agent_router, prefix="/agent")

    return app


app = create_app()
