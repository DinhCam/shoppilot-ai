"""Pydantic domain schemas shared across adapters, AI pipeline, and API routes."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class ChannelType(StrEnum):
    FB_LIVE = "fb_live"
    FB_MESSENGER = "fb_messenger"
    ZALO_COPILOT = "zalo"


class IntentType(StrEnum):
    ORDER = "CHOT_DON"
    INQUIRY = "HOI_HANG"
    CANCEL_OR_CHANGE = "HUY_DOI"
    PAYMENT_BILL = "CHUYEN_KHOAN"
    ADDRESS_INFO = "THONG_TIN_GIAO"
    ENGAGEMENT = "TUONG_TAC"
    COMPLAINT = "KHIEU_NAI"


class UnifiedMessage(BaseModel):
    """Canonical inbound event normalized from FB Live, FB Messenger, or Zalo Copilot."""

    channel: ChannelType
    external_user_id: str
    customer_name: str = "Khách hàng"
    external_mid: str | None = None
    external_thread_id: str | None = None
    text: str = ""
    image_bytes: bytes | None = None
    image_mime_type: str | None = None
    is_echo: bool = False  # True when shop owner manually replies on Messenger
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class ExtractedOrderItem(BaseModel):
    product_code: str | None = Field(default=None, description="Mã sản phẩm, ví dụ AT01, AT05")
    color: str | None = Field(default=None, description="Màu sắc, ví dụ Trắng, Đen, Be, Hồng")
    size: str | None = Field(default=None, description="Size áo, ví dụ S, M, L, XL, 2XL")
    quantity: int = Field(default=1, ge=1, le=50)


class ExtractedOrder(BaseModel):
    """Structured output returned by Gemini for livestream/chat order parsing."""

    intent: Literal[
        "CHOT_DON",
        "HOI_HANG",
        "HUY_DOI",
        "CHUYEN_KHOAN",
        "THONG_TIN_GIAO",
        "TUONG_TAC",
        "KHIEU_NAI",
    ] = "HOI_HANG"
    items: list[ExtractedOrderItem] = Field(default_factory=list)
    phone: str | None = None
    address: str | None = None
    weight_kg: float | None = None
    height_cm: float | None = None
    merge_with_existing: bool = False
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    reason: str = ""


class BillExtraction(BaseModel):
    """Structured extraction from a Vietnamese bank transfer receipt screenshot."""

    is_bank_receipt: bool = False
    amount_vnd: int | None = None
    transfer_note: str | None = None
    bank_name: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


class OrchestratorResult(BaseModel):
    """Unified output of the AI Orchestrator for all channels."""

    channel: ChannelType
    intent: IntentType
    skipped_by_ml_filter: bool = False
    cache_hit: bool = False
    ai_paused: bool = False
    needs_approval: bool = False
    approval_reason: str | None = None
    auto_reply_allowed: bool = False
    suggested_reply: str = ""
    private_reply_text: str | None = None
    order_id: int | None = None
    matched_products: list[str] = Field(default_factory=list)
    bill_info: BillExtraction | None = None
    confidence: float = 0.0
    model_used: str = "ml-local"
    latency_ms: int = 0
    estimated_cost_usd: float = 0.0
    warnings: list[str] = Field(default_factory=list)
