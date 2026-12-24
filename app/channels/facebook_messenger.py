"""Facebook Fanpage Messenger adapter (24h window guard + Human Takeover echo)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.channels.base import ChannelAdapter
from app.core.config import get_settings
from app.schemas.domain import ChannelType, UnifiedMessage

logger = logging.getLogger(__name__)


class FacebookMessengerAdapter(ChannelAdapter):
    """Parses Meta Messenger webhooks including is_echo for Human Takeover."""

    def parse_events(self, payload: dict[str, Any]) -> list[UnifiedMessage]:
        events: list[UnifiedMessage] = []
        for entry in payload.get("entry", []):
            for messaging in entry.get("messaging", []):
                msg = messaging.get("message")
                if not msg:
                    continue
                is_echo = bool(msg.get("is_echo", False))
                sender_id = str(messaging.get("sender", {}).get("id", ""))
                recipient_id = str(messaging.get("recipient", {}).get("id", ""))
                # When owner replies from Page, customer is the recipient
                customer_psid = recipient_id if is_echo else sender_id
                if not customer_psid:
                    continue
                text = msg.get("text") or ""
                attachments = msg.get("attachments") or []
                if not text and attachments:
                    text = "[Khách gửi hình ảnh qua Messenger]"
                events.append(
                    UnifiedMessage(
                        channel=ChannelType.FB_MESSENGER,
                        external_user_id=customer_psid,
                        customer_name=messaging.get("sender", {}).get("name")
                        or f"Khách Messenger ({customer_psid[-4:]})",
                        external_mid=msg.get("mid"),
                        external_thread_id=customer_psid,
                        text=text,
                        is_echo=is_echo,
                    )
                )
        return events

    @staticmethod
    def is_within_24h_window(last_customer_msg_at: datetime | None) -> bool:
        """Enforce Meta's 24-hour standard messaging window rule."""
        if last_customer_msg_at is None:
            return False
        return datetime.utcnow() - last_customer_msg_at <= timedelta(hours=24)

    async def send_reply(self, recipient_id: str, text: str) -> bool:
        """Send a Messenger reply via official Meta Send API."""
        settings = get_settings()
        if not settings.fb_page_access_token:
            logger.info("[DRY-RUN FB Messenger -> %s]: %s", recipient_id, text)
            return False
        url = "https://graph.facebook.com/v22.0/me/messages"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                params={"access_token": settings.fb_page_access_token},
                json={
                    "recipient": {"id": recipient_id},
                    "messaging_type": "RESPONSE",
                    "message": {"text": text},
                },
            )
            if resp.is_success:
                return True
            logger.warning("Messenger send failed (%s): %s", resp.status_code, resp.text)
            return False
