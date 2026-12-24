"""Official google-genai SDK wrapper (Interactions API + Embedding 2 + Decision 2 + Demo Fallback)."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from dataclasses import dataclass

from google import genai
from google.genai import types

from app.ai.retrieval import RetrievalHit, normalize_vi
from app.core.config import get_settings
from app.core.security import extract_vn_phone
from app.schemas.domain import BillExtraction, ExtractedOrder, ExtractedOrderItem

logger = logging.getLogger(__name__)

# Approximate pricing per 1M tokens for observability estimation
_COST_PER_1M_INPUT = {
    "gemini-3.5-flash-lite": 0.10,
    "gemini-helium": 0.30,
    "gemini-decision-2": 0.10,
    "demo-fallback": 0.0,
}
_COST_PER_1M_OUTPUT = {
    "gemini-3.5-flash-lite": 0.40,
    "gemini-helium": 1.20,
    "gemini-decision-2": 0.0,
    "demo-fallback": 0.0,
}


@dataclass
class LlmCallMeta:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    interaction_id: str | None = None

    @property
    def estimated_cost_usd(self) -> float:
        in_rate = _COST_PER_1M_INPUT.get(self.model, 0.25)
        out_rate = _COST_PER_1M_OUTPUT.get(self.model, 1.0)
        return (self.input_tokens * in_rate + self.output_tokens * out_rate) / 1_000_000


class GeminiService:
    """Encapsulates all Gemini API calls with automatic local fallback when GEMINI_API_KEY is unset."""

    def __init__(self) -> None:
        self._settings = get_settings()
        self._client: genai.Client | None = None
        self._beta_client: genai.Client | None = None

    def _get_client(self, beta: bool = False) -> genai.Client | None:
        settings = get_settings()
        if not settings.has_gemini_key:
            return None
        if beta:
            if self._beta_client is None:
                self._beta_client = genai.Client(
                    api_key=settings.gemini_api_key,
                    http_options={"api_version": "v1beta", "timeout": 25_000},
                )
            return self._beta_client
        if self._client is None:
            self._client = genai.Client(
                api_key=settings.gemini_api_key,
                http_options={"timeout": 25_000},
            )
        return self._client

    async def embed_text(self, text: str, task: str = "question answering") -> list[float] | None:
        """Generate normalized embedding via gemini-embedding-2."""
        client = self._get_client()
        if client is None:
            return None
        settings = get_settings()
        formatted = f"task: {task} | query: {text}"
        try:
            resp = await asyncio.to_thread(
                client.models.embed_content,
                model=settings.gemini_embedding_model,
                contents=formatted,
                config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dim),
            )
            return list(resp.embeddings[0].values)
        except Exception as exc:
            logger.warning("Gemini embed_text failed, falling back to BM25: %s", exc)
            return None

    async def embed_image(self, image_bytes: bytes, mime_type: str = "image/jpeg") -> list[float] | None:
        """Generate multimodal image embedding via gemini-embedding-2 for Image-to-SKU search."""
        client = self._get_client()
        if client is None:
            return None
        settings = get_settings()
        try:
            part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
            resp = await asyncio.to_thread(
                client.models.embed_content,
                model=settings.gemini_embedding_model,
                contents=[part],
                config=types.EmbedContentConfig(output_dimensionality=settings.embedding_dim),
            )
            return list(resp.embeddings[0].values)
        except Exception as exc:
            logger.warning("Gemini embed_image failed: %s", exc)
            return None

    async def decide_routing(self, text: str) -> tuple[bool, float]:
        """Optional calibrated escalation decision via gemini-decision-2 (0 output tokens)."""
        settings = get_settings()
        if not settings.use_decision_api:
            return False, 0.0
        client = self._get_client(beta=True)
        if client is None:
            return False, 0.0
        try:
            result = await asyncio.to_thread(
                client.decisions.create,
                model=settings.gemini_decision_model,
                input=text,
                questions={
                    "needs_human_review": {
                        "type": "noul",
                        "instructions": (
                            "Does this Vietnamese customer message involve a complaint, refund/return, "
                            "price bargaining, or ambiguous issue requiring the shop owner to handle manually?"
                        ),
                    }
                },
            )
            ans = result.answers["needs_human_review"]
            return bool(ans.noul >= 0.65), float(ans.confidence)
        except Exception as exc:
            logger.warning("gemini-decision-2 unavailable, falling back: %s", exc)
            return False, 0.0

    async def extract_order(
        self,
        text: str,
        catalog_summary: str,
    ) -> tuple[ExtractedOrder, LlmCallMeta]:
        """Extract structured order JSON from noisy Vietnamese livestream/chat messages."""
        client = self._get_client()
        settings = get_settings()
        if client is None:
            return _fallback_extract_order(text), LlmCallMeta(model="demo-fallback")

        prompt = (
            "Bạn là hệ thống bóc tách đơn hàng cho shop 'Áo thun Lê Lan'.\n"
            "Hãy phân tích tin nhắn tiếng Việt (có thể viết tắt, không dấu, teencode) và trả về JSON đúng schema.\n"
            "Danh mục sản phẩm hiện có:\n"
            f"{catalog_summary}\n\n"
            f"Tin nhắn khách: {text}\n"
            "Quy tắc: Chỉ dùng mã áo có trong danh mục nếu nhận diện được; không tự bịa mã áo hoặc SĐT."
        )
        try:
            interaction = await asyncio.to_thread(
                client.interactions.create,
                model=settings.gemini_fast_model,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": ExtractedOrder.model_json_schema(),
                },
                store=False,
            )
            parsed = ExtractedOrder.model_validate_json(interaction.output_text)
            usage = getattr(interaction, "usage", None)
            meta = LlmCallMeta(
                model=settings.gemini_fast_model,
                input_tokens=getattr(usage, "total_input_tokens", 0) or 0,
                output_tokens=getattr(usage, "total_output_tokens", 0) or 0,
            )
            return parsed, meta
        except Exception as exc:
            logger.warning("Gemini extract_order failed, using fallback parser: %s", exc)
            return _fallback_extract_order(text), LlmCallMeta(model="demo-fallback")

    async def analyze_image(
        self,
        image_bytes: bytes,
        mime_type: str,
        user_text: str,
        catalog_summary: str,
    ) -> tuple[BillExtraction, str, LlmCallMeta]:
        """Inspect a Zalo/Messenger screenshot: detect bank transfer receipt OR match T-shirt SKU."""
        client = self._get_client()
        settings = get_settings()
        if client is None:
            return (
                BillExtraction(is_bank_receipt=False, confidence=0.5),
                "Chế độ Demo chưa cấu hình GEMINI_API_KEY: vui lòng nhập API key trong .env để AI đọc ảnh mẫu áo và ảnh bill chuyển khoản tự động.",
                LlmCallMeta(model="demo-fallback"),
            )

        b64 = base64.b64encode(image_bytes).decode("utf-8")
        try:
            # First extract structured bill receipt info
            bill_interaction = await asyncio.to_thread(
                client.interactions.create,
                model=settings.gemini_agent_model,
                input=[
                    {"type": "image", "mime_type": mime_type, "data": b64},
                    {
                        "type": "text",
                        "text": (
                            "Kiểm tra ảnh này có phải ảnh chuyển khoản ngân hàng Việt Nam không. "
                            "Nếu đúng, trích xuất số tiền (amount_vnd dạng số nguyên), nội dung chuyển khoản và tên ngân hàng."
                        ),
                    },
                ],
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": BillExtraction.model_json_schema(),
                },
                store=False,
            )
            bill = BillExtraction.model_validate_json(bill_interaction.output_text)
            usage = getattr(bill_interaction, "usage", None)
            meta = LlmCallMeta(
                model=settings.gemini_agent_model,
                input_tokens=getattr(usage, "total_input_tokens", 0) or 0,
                output_tokens=getattr(usage, "total_output_tokens", 0) or 0,
            )
            if bill.is_bank_receipt:
                return bill, "", meta

            # Otherwise match shirt image against catalog
            shirt_interaction = await asyncio.to_thread(
                client.interactions.create,
                model=settings.gemini_agent_model,
                input=[
                    {"type": "image", "mime_type": mime_type, "data": b64},
                    {
                        "type": "text",
                        "text": (
                            f"Khách gửi ảnh này kèm lời nhắn: '{user_text}'.\n"
                            f"Danh mục shop Áo thun Lê Lan:\n{catalog_summary}\n"
                            "Hãy mô tả ngắn mẫu áo trong ảnh, gợi ý mã áo khớp nhất trong danh mục (nếu có) "
                            "và soạn 1 câu trả lời thân thiện bằng tiếng Việt xưng 'em/shop' gọi khách là 'chị/anh'."
                        ),
                    },
                ],
                store=False,
            )
            usage2 = getattr(shirt_interaction, "usage", None)
            meta.input_tokens += getattr(usage2, "total_input_tokens", 0) or 0
            meta.output_tokens += getattr(usage2, "total_output_tokens", 0) or 0
            return bill, (shirt_interaction.output_text or "").strip(), meta
        except Exception as exc:
            logger.warning("Gemini analyze_image failed: %s", exc)
            return (
                BillExtraction(is_bank_receipt=False, confidence=0.0),
                "Em đã nhận được ảnh rồi ạ, chị đợi cô Lan kiểm tra kỹ mẫu này và báo lại ngay nhé!",
                LlmCallMeta(model="demo-fallback"),
            )

    async def generate_grounded_reply(
        self,
        *,
        customer_name: str,
        user_text: str,
        rag_hits: list[RetrievalHit],
        order_context: str = "",
        previous_interaction_id: str | None = None,
        use_agent_model: bool = False,
    ) -> tuple[str, LlmCallMeta]:
        """Generate a friendly, strictly grounded Vietnamese reply using Interactions API."""
        client = self._get_client()
        settings = get_settings()
        if client is None:
            reply = _fallback_reply(customer_name, user_text, rag_hits, order_context)
            return reply, LlmCallMeta(model="demo-fallback")

        model = settings.gemini_agent_model if use_agent_model else settings.gemini_fast_model
        context_block = "\n".join(f"- [{h.ref_id}] {h.content}" for h in rag_hits) or "Không có tài liệu liên quan."
        system_instruction = (
            f"Bạn là trợ lý bán hàng thân thiện của shop '{settings.shop_name}'.\n"
            "QUY TẮC BẮT BUỘC (GUARDRAILS):\n"
            "1. Chỉ báo giá, size, màu và tồn kho ĐÚNG THEO dữ liệu hệ thống cung cấp bên dưới. Tuyệt đối KHÔNG tự bịa giá, không tự hứa giảm giá.\n"
            "2. Giọng văn tự nhiên, lễ phép, gần gũi như chủ shop bán hàng online Việt Nam (xưng 'em/shop', gọi khách là 'chị/anh'), ngắn gọn 2-4 câu.\n"
            "3. Nếu thiếu thông tin hoặc hết size/màu, báo thật lòng và gợi ý màu/size còn hàng.\n"
        )
        prompt = (
            f"Tên khách: {customer_name}\n"
            f"Dữ liệu kho & chính sách (Ground Truth):\n{context_block}\n"
            f"{('Thông tin đơn hàng vừa xử lý: ' + order_context) if order_context else ''}\n\n"
            f"Khách nhắn: {user_text}"
        )
        try:
            kwargs: dict = {
                "model": model,
                "system_instruction": system_instruction,
                "input": prompt,
                "store": True,
            }
            if previous_interaction_id:
                kwargs["previous_interaction_id"] = previous_interaction_id
            interaction = await asyncio.to_thread(client.interactions.create, **kwargs)
            usage = getattr(interaction, "usage", None)
            meta = LlmCallMeta(
                model=model,
                input_tokens=getattr(usage, "total_input_tokens", 0) or 0,
                output_tokens=getattr(usage, "total_output_tokens", 0) or 0,
                interaction_id=getattr(interaction, "id", None),
            )
            return (interaction.output_text or "").strip(), meta
        except Exception as exc:
            logger.warning("Gemini generate_grounded_reply failed: %s", exc)
            return _fallback_reply(customer_name, user_text, rag_hits, order_context), LlmCallMeta(
                model="demo-fallback"
            )


# --- Local rule-based fallback so the app works smoothly out-of-the-box before API key is added ---

_SKU_RE = re.compile(r"\b(AT\s*\d{1,3})\b", re.IGNORECASE)
_SIZE_RE = re.compile(r"\b(?:size|sz)?\s*(2XL|XXL|XL|S|M|L)\b", re.IGNORECASE)
_QTY_RE = re.compile(r"\b(\d{1,2})\s*(?:cai|ao|cái|áo|chiec|chiếc)?\b", re.IGNORECASE)
_WEIGHT_RE = re.compile(r"(\d{2,3})\s*(?:kg|ky|ký|can|cân)\b", re.IGNORECASE)
_HEIGHT_RE = re.compile(r"(?:1m(\d{2})|(\d{3})\s*cm)", re.IGNORECASE)
_COLOR_MAP = {
    "trang": "Trắng",
    "den": "Đen",
    "be": "Be",
    "xanh reu": "Xanh Rêu",
    "xanh than": "Xanh Than",
    "hong phan": "Hồng Phấn",
    "hong": "Hồng Phấn",
    "kem": "Kem",
    "do do": "Đỏ Đô",
    "do": "Đỏ Đô",
    "xam": "Xám Tiêu",
}


def _fallback_extract_order(text: str) -> ExtractedOrder:
    norm = normalize_vi(text)
    phone = extract_vn_phone(text)
    sku_matches = [re.sub(r"\s+", "", m).upper() for m in _SKU_RE.findall(norm)]

    color: str | None = None
    for key, canonical in _COLOR_MAP.items():
        if key in norm:
            color = canonical
            break

    # Remove SKU and phone before extracting size/qty so digits don't collide
    cleaned = _SKU_RE.sub(" ", norm)
    if phone:
        cleaned = cleaned.replace(phone, " ")

    size_match = _SIZE_RE.search(cleaned)
    size = size_match.group(1).upper() if size_match else None
    if size == "XXL":
        size = "2XL"

    weight_match = _WEIGHT_RE.search(norm)
    weight_kg = float(weight_match.group(1)) if weight_match else None
    height_cm: float | None = None
    h_match = _HEIGHT_RE.search(norm)
    if h_match:
        height_cm = float(f"1{h_match.group(1)}") if h_match.group(1) else float(h_match.group(2))

    # Quantity (ignore weights/heights/prices)
    qty = 1
    for m in _QTY_RE.finditer(cleaned):
        val = int(m.group(1))
        if 1 <= val <= 20 and (weight_kg is None or val != int(weight_kg)):
            qty = val
            break

    if any(w in norm for w in ("huy", "bo don", "doi size", "sua size")):
        intent = "HUY_DOI"
    elif any(w in norm for w in ("chuyen khoan", "da ck", "bill", "stk")):
        intent = "CHUYEN_KHOAN"
    elif sku_matches and any(
        w in norm for w in ("con ", "bao nhieu", "gia ", "khong", "ko", "vua ", "hay ", "size gi", "mac ")
    ):
        intent = "HOI_HANG"
    elif sku_matches or any(w in norm for w in ("chot", "lay em", "lay e", "dat ", "don don")):
        intent = "CHOT_DON"
    elif phone and any(w in norm for w in ("dia chi", "quan ", "phuong ", "duong ", "huyen ", "tinh ", "tp")):
        intent = "THONG_TIN_GIAO"
    else:
        intent = "HOI_HANG"

    items = [
        ExtractedOrderItem(product_code=sku, color=color, size=size, quantity=qty)
        for sku in sku_matches
    ]
    address = text.strip() if intent == "THONG_TIN_GIAO" else None

    return ExtractedOrder(
        intent=intent,
        items=items,
        phone=phone,
        address=address,
        weight_kg=weight_kg,
        height_cm=height_cm,
        merge_with_existing="don don" in norm or "them " in norm,
        confidence=0.92 if (intent == "CHOT_DON" and items and size) else 0.86,
        reason="local-fallback-parser",
    )


def _recommend_size_from_weight(weight_kg: float) -> str:
    if weight_kg < 48:
        return "S"
    if weight_kg < 56:
        return "M"
    if weight_kg < 65:
        return "L"
    if weight_kg < 75:
        return "XL"
    return "2XL"


def _fallback_reply(
    customer_name: str,
    user_text: str,
    rag_hits: list[RetrievalHit],
    order_context: str,
) -> str:
    if order_context:
        return (
            f"Dạ em cảm ơn {customer_name} đã ủng hộ Áo thun Lê Lan ạ! "
            f"{order_context} Chị kiểm tra lại giúp em nhé ❤️"
        )
    norm = normalize_vi(user_text)
    weight_match = _WEIGHT_RE.search(norm)
    if weight_match:
        kg = float(weight_match.group(1))
        sz = _recommend_size_from_weight(kg)
        return (
            f"Dạ với cân nặng {int(kg)}kg, bên shop Áo thun Lê Lan tư vấn mình mặc **size {sz}** là vừa đẹp "
            f"(thích rộng thoải mái hơn thì nhích lên 1 size ạ). Chị thích mã áo nào để em kiểm tra kho ngay nhé!"
        )
    if rag_hits:
        top = rag_hits[0]
        return f"Dạ em gửi thông tin từ shop Áo thun Lê Lan ạ: {top.content}"
    return (
        f"Dạ chào {customer_name}, shop Áo thun Lê Lan nghe ạ! "
        "Chị nhắn em mã áo hoặc cân nặng/chiều cao để em kiểm tra tồn kho và tư vấn size chuẩn cho mình nhé."
    )


gemini_service = GeminiService()
