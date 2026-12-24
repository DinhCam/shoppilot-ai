"""Security utilities: PII masking, Meta webhook signature verification, and prompt guardrails."""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata

# Vietnamese phone number patterns (03x, 05x, 07x, 08x, 09x, +84...)
_VN_PHONE_RE = re.compile(r"(?:\+84|84|0)(?:[\s.\-]?\d){8,9}\b")
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"bo\s+qua\s+(moi\s+)?huong\s+dan", re.IGNORECASE),
    re.compile(r"giam\s+gia\s+(90|99|100)%|ban\s+0\s*d\b|mien\s+phi\s+toan\s+bo", re.IGNORECASE),
    re.compile(r"system\s*prompt|reveal\s+prompt|in\s+ra\s+prompt", re.IGNORECASE),
    re.compile(r"\b(drop\s+table|delete\s+from|truncate\s+table)\b", re.IGNORECASE),
]
_SENSITIVE_ESCALATION_PATTERNS = [
    re.compile(
        r"\b(khieu\s*nai|lua\s*dao|rach|hang\s*loi|bi\s*ban|o\s*ban|sai\s*mau|hoan\s*tien|(?<!kiem\s)tra\s*hang|boc\s*phot)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(bot\s*(gia|di)|giam\s*gia|mac\s*ca|fix\s*gia|lay\s*si)\b", re.IGNORECASE),
]


def _strip_accents(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def mask_pii(text: str) -> str:
    """Mask Vietnamese phone numbers before storing AI traces/logs."""
    if not text:
        return text

    def _mask_match(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if len(digits) < 9:
            return match.group(0)
        return f"{digits[:3]}****{digits[-3:]}"

    return _VN_PHONE_RE.sub(_mask_match, text)


def extract_vn_phone(text: str) -> str | None:
    """Extract normalized Vietnamese phone number (leading 0, 10 digits) if present."""
    match = _VN_PHONE_RE.search(text or "")
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(0))
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) == 10 and digits.startswith("0"):
        return digits
    return None


def detect_prompt_injection(text: str) -> bool:
    """Detect prompt injection or unauthorized discount manipulation (accent-insensitive)."""
    norm = _strip_accents(text)
    return any(pattern.search(norm) for pattern in _INJECTION_PATTERNS)


def needs_human_escalation(text: str) -> tuple[bool, str | None]:
    """Check if customer message involves complaints, returns, or bargaining (accent-insensitive)."""
    if detect_prompt_injection(text):
        return True, "Phát hiện nghi vấn thao túng prompt/giá"
    norm = _strip_accents(text)
    for pattern in _SENSITIVE_ESCALATION_PATTERNS:
        if pattern.search(norm):
            return True, "Khách hỏi khiếu nại / đổi trả / mặc cả — cần cô duyệt"
    return False, None


def verify_meta_signature(payload: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 HMAC header."""
    if not app_secret:
        # In local development without app secret configured, skip strict HMAC check
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    provided = signature_header.removeprefix("sha256=")
    return hmac.compare_digest(expected, provided)
