"""Tests for Meta webhook security, PII masking, and message idempotency."""

import hashlib
import hmac

import pytest

from app.ai.orchestrator import process_incoming_message
from app.core.security import mask_pii, verify_meta_signature
from app.db.session import normalize_database_url
from app.schemas.domain import ChannelType, UnifiedMessage


def test_supabase_database_url_normalization():
    url, args = normalize_database_url(
        "postgresql://postgres.abc:pass@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )
    assert url.startswith("postgresql+asyncpg://")
    assert "sslmode" not in url
    assert args.get("ssl") == "require"


def test_pii_masking_hides_vn_phone_numbers():
    masked = mask_pii("Chốt AT01 trắng M, SĐT 0912345678 giao quận 1")
    assert "0912345678" not in masked
    assert "091****678" in masked


def test_meta_signature_verification():
    secret = "test_secret_key"
    body = b'{"object":"page","entry":[]}'
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert verify_meta_signature(body, sig, secret) is True
    assert verify_meta_signature(body, "sha256=badsignature", secret) is False


@pytest.mark.asyncio
async def test_meta_webhook_verify_handshake(client):
    r_ok = await client.get(
        "/webhooks/meta",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "shoppilot_lelan_verify_2026",
            "hub.challenge": "123456",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.text == "123456"

    r_bad = await client.get(
        "/webhooks/meta",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "123"},
    )
    assert r_bad.status_code == 403


@pytest.mark.asyncio
async def test_message_idempotency_deduplication(db_session):
    msg = UnifiedMessage(
        channel=ChannelType.FB_MESSENGER,
        external_user_id="fb_dedup_1",
        customer_name="Khách A",
        external_mid="mid.unique.12345",
        text="ship bao nhieu vay shop",
    )
    first = await process_incoming_message(db_session, msg)
    second = await process_incoming_message(db_session, msg)
    assert first.model_used != "idempotency-dedup"
    assert second.model_used == "idempotency-dedup"
