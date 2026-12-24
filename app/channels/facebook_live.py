"""Facebook Fanpage Live Comment adapter + Private Replies API helper."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.channels.base import ChannelAdapter
from app.core.config import get_settings
from app.schemas.domain import ChannelType, UnifiedMessage

logger = logging.getLogger(__name__)


class FacebookLiveAdapter(ChannelAdapter):
    """Parses Meta Fanpage live/feed comment webhooks and supports Private Replies."""

    def parse_events(self, payload: dict[str, Any]) -> list[UnifiedMessage]:
        messages: list[UnifiedMessage] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                if change.get("field") not in {"feed", "live_videos"}:
                    continue
                value = change.get("value", {})
                if value.get("item") != "comment" and "message" not in value:
                    continue
                sender = value.get("from", {})
                comment_id = value.get("comment_id") or value.get("id")
                sender_id = str(sender.get("id") or f"fb_live_{comment_id or 'anon'}")
                settings = get_settings()
                # Ignore comments posted by the Page itself
                if sender_id == settings.fb_page_id:
                    continue
                messages.append(
                    UnifiedMessage(
                        channel=ChannelType.FB_LIVE,
                        external_user_id=sender_id,
                        customer_name=sender.get("name") or "Khách Live FB",
                        external_mid=str(comment_id) if comment_id else None,
                        external_thread_id=str(sender_id),
                        text=value.get("message") or "",
                    )
                )
        return messages

    async def send_reply(self, recipient_id: str, text: str) -> bool:
        """Send a Private Reply to a livestream comment via official Meta Graph API."""
        settings = get_settings()
        if not settings.fb_page_access_token:
            logger.info("[DRY-RUN FB Private Reply -> %s]: %s", recipient_id, text)
            return False
        url = f"https://graph.facebook.com/v22.0/{recipient_id}/private_replies"
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url,
                params={"access_token": settings.fb_page_access_token},
                json={"message": text},
            )
            if resp.is_success:
                return True
            logger.warning("FB private reply failed (%s): %s", resp.status_code, resp.text)
            return False
