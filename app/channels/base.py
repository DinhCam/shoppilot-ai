"""Channel Adapter base interface (Hexagonal Architecture)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.schemas.domain import UnifiedMessage


class ChannelAdapter(ABC):
    """Normalizes platform-specific payloads into UnifiedMessage and sends replies back."""

    @abstractmethod
    def parse_events(self, payload: dict[str, Any]) -> list[UnifiedMessage]:
        """Parse incoming webhook/request payload into canonical messages."""

    @abstractmethod
    async def send_reply(self, recipient_id: str, text: str) -> bool:
        """Send an outbound reply on this channel (returns True if sent)."""
