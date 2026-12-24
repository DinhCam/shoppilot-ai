"""Official Meta Webhook endpoint for Facebook Fanpage Live Comments & Messenger Inbox."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.channels.facebook_live import FacebookLiveAdapter
from app.channels.facebook_messenger import FacebookMessengerAdapter
from app.core.config import get_settings
from app.core.queue import event_queue
from app.core.security import verify_meta_signature

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

fb_live_adapter = FacebookLiveAdapter()
fb_messenger_adapter = FacebookMessengerAdapter()


@router.get("/meta", response_class=PlainTextResponse)
async def verify_meta_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
) -> str:
    """Meta webhook challenge verification handshake."""
    settings = get_settings()
    if hub_mode == "subscribe" and hub_verify_token == settings.fb_verify_token:
        return hub_challenge
    raise HTTPException(status_code=403, detail="Invalid Meta webhook verification token")


@router.post("/meta")
async def receive_meta_webhook(request: Request) -> dict:
    """Verify HMAC signature, enqueue events asynchronously, and return 200 OK within <5s."""
    settings = get_settings()
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_signature(raw_body, signature, settings.fb_app_secret):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256 signature")

    payload = await request.json()
    live_msgs = fb_live_adapter.parse_events(payload)
    messenger_msgs = fb_messenger_adapter.parse_events(payload)

    enqueued = 0
    for msg in [*live_msgs, *messenger_msgs]:
        await event_queue.enqueue({"message": msg.model_dump(mode="json")})
        enqueued += 1

    return {"status": "accepted", "enqueued": enqueued}
