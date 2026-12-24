"""Zalo Personal 1-click Copilot adapter (100% account-safe, zero unofficial bots)."""

from __future__ import annotations

from typing import Any

from app.channels.base import ChannelAdapter
from app.schemas.domain import ChannelType, UnifiedMessage


class ZaloCopilotAdapter(ChannelAdapter):
    """Wraps pasted Zalo customer messages/screenshots into UnifiedMessage."""

    def parse_events(self, payload: dict[str, Any]) -> list[UnifiedMessage]:
        customer_name = (payload.get("customer_name") or "Khách Zalo").strip()
        phone = (payload.get("phone") or "").strip()
        user_id = f"zalo_{phone or customer_name.lower().replace(' ', '_')}"
        return [
            UnifiedMessage(
                channel=ChannelType.ZALO_COPILOT,
                external_user_id=user_id,
                customer_name=customer_name,
                external_thread_id=user_id,
                text=(payload.get("text") or "").strip(),
                image_bytes=payload.get("image_bytes"),
                image_mime_type=payload.get("image_mime_type"),
            )
        ]

    async def send_reply(self, recipient_id: str, text: str) -> bool:
        # Personal Zalo mode intentionally never auto-sends; owner copies draft in 1 click.
        return False
