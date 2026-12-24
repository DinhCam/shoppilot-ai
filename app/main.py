"""ShopPilot AI FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from app.ai.orchestrator import process_incoming_message
from app.api.routes_api import router as api_router
from app.api.routes_web import router as web_router
from app.api.routes_webhooks import fb_live_adapter, fb_messenger_adapter
from app.api.routes_webhooks import router as webhooks_router
from app.core.config import get_settings
from app.core.queue import event_queue
from app.db.seed import seed_initial_data
from app.db.session import AsyncSessionLocal, init_db
from app.schemas.domain import ChannelType, UnifiedMessage

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger(__name__)


async def _handle_queued_event(item: dict[str, Any]) -> dict[str, Any] | None:
    """Background worker handler for queued Meta Webhook events."""
    msg = UnifiedMessage.model_validate(item["message"])
    async with AsyncSessionLocal() as session:
        result = await process_incoming_message(session, msg)
        # Dispatch official Meta replies when allowed
        if result.channel == ChannelType.FB_LIVE and result.private_reply_text and msg.external_mid:
            await fb_live_adapter.send_reply(msg.external_mid, result.private_reply_text)
        elif result.channel == ChannelType.FB_MESSENGER and result.auto_reply_allowed and result.suggested_reply:
            await fb_messenger_adapter.send_reply(msg.external_user_id, result.suggested_reply)
        return {
            "channel": str(result.channel),
            "customer": msg.customer_name,
            "intent": str(result.intent),
            "order_id": result.order_id,
        }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    async with AsyncSessionLocal() as session:
        await seed_initial_data(session)
    event_queue.start_worker(_handle_queued_event)
    logger.info("ShopPilot AI ready (%s)", get_settings().shop_name)
    yield
    await event_queue.stop_worker()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(web_router)
    app.include_router(api_router)
    app.include_router(webhooks_router)
    return app


app = create_app()
