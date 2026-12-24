"""Tests for Tier 1 local scikit-learn comment filter."""

from app.ai.ml_filter import local_comment_filter
from app.schemas.domain import IntentType


def test_ml_filter_skips_pure_engagement_noise():
    for text in ["dep qua co oi", "tim tim", "da chia se live", "."]:
        skip, conf = local_comment_filter.should_skip_llm(text)
        assert skip is True, f"Expected noise comment to be skipped: {text}"
        assert conf >= 0.72


def test_ml_filter_never_drops_order_or_sku():
    for text in ["AT01 1 trang M 0912345678", "chot AT05 2 den L", "55kg mac size gi co"]:
        skip, _ = local_comment_filter.should_skip_llm(text)
        assert skip is False, f"Should not skip business comment: {text}"


def test_ml_filter_recognizes_order_intent():
    intent, _ = local_comment_filter.predict("chot don AT05 1 den size L")
    assert intent == IntentType.ORDER
