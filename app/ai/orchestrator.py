"""Core Omnichannel AI Orchestrator tying ML Filter, Cache, Hybrid RAG, Gemini, Guardrails, and SQL."""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.cache import lookup_semantic_cache, store_semantic_cache
from app.ai.gemini_client import LlmCallMeta, gemini_service
from app.ai.ml_filter import local_comment_filter
from app.ai.retrieval import hybrid_search
from app.channels.facebook_messenger import FacebookMessengerAdapter
from app.core.config import get_settings
from app.core.security import extract_vn_phone, mask_pii, needs_human_escalation
from app.db.models import AiTrace, Conversation, Message, Order, Product
from app.schemas.domain import (
    ChannelType,
    IntentType,
    OrchestratorResult,
    UnifiedMessage,
)
from app.services.inventory_service import (
    find_or_create_customer,
    mark_order_paid,
    reserve_and_create_order,
)


async def _get_catalog_summary(session: AsyncSession) -> str:
    products = (await session.execute(select(Product).order_by(Product.code))).scalars().all()
    lines = []
    for p in products:
        avail = ", ".join(
            f"{v.color}-{v.size}({v.available_qty})" for v in p.variants if v.available_qty > 0
        )
        lines.append(f"- {p.code}: {p.name} | {p.price_vnd:,}đ | Còn: {avail or 'Hết hàng'}")
    return "\n".join(lines)


async def _get_or_create_conversation(
    session: AsyncSession,
    customer_id: int,
    msg: UnifiedMessage,
) -> Conversation:
    thread_id = msg.external_thread_id or msg.external_user_id
    conv = (
        await session.execute(
            select(Conversation).where(
                Conversation.channel == str(msg.channel),
                Conversation.external_thread_id == thread_id,
            )
        )
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(
            customer_id=customer_id,
            channel=str(msg.channel),
            external_thread_id=thread_id,
        )
        session.add(conv)
        await session.flush()
    return conv


async def process_incoming_message(
    session: AsyncSession,
    msg: UnifiedMessage,
) -> OrchestratorResult:
    """Process any inbound event (FB Live, FB Messenger, Zalo Copilot) end-to-end."""
    t0 = time.perf_counter()
    settings = get_settings()

    # 0. Idempotency check (prevent duplicate replies when Meta retries webhooks)
    if msg.external_mid:
        existing_mid = (
            await session.execute(select(Message).where(Message.external_mid == msg.external_mid))
        ).scalar_one_or_none()
        if existing_mid is not None:
            return OrchestratorResult(
                channel=msg.channel,
                intent=IntentType.ENGAGEMENT,
                skipped_by_ml_filter=True,
                suggested_reply="",
                model_used="idempotency-dedup",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

    phone = extract_vn_phone(msg.text)
    customer = await find_or_create_customer(
        session,
        external_fb_id=msg.external_user_id if msg.channel != ChannelType.ZALO_COPILOT else None,
        name=msg.customer_name,
        phone=phone,
    )
    conv = await _get_or_create_conversation(session, customer.id, msg)

    # 1. Human Takeover (when shop owner manually replies on Messenger, pause AI for 30 min)
    if msg.is_echo:
        conv.ai_paused_until = datetime.utcnow() + timedelta(
            minutes=settings.human_takeover_pause_minutes
        )
        session.add(
            Message(
                conversation_id=conv.id,
                external_mid=msg.external_mid,
                sender="owner",
                content=msg.text,
                masked_content=mask_pii(msg.text),
            )
        )
        await session.commit()
        return OrchestratorResult(
            channel=msg.channel,
            intent=IntentType.ENGAGEMENT,
            ai_paused=True,
            model_used="human-takeover",
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    conv.last_customer_msg_at = datetime.utcnow()

    # Check if AI is currently paused because owner took over the conversation
    if (
        msg.channel == ChannelType.FB_MESSENGER
        and conv.ai_paused_until
        and conv.ai_paused_until > datetime.utcnow()
    ):
        session.add(
            Message(
                conversation_id=conv.id,
                external_mid=msg.external_mid,
                sender="customer",
                content=msg.text,
                masked_content=mask_pii(msg.text),
            )
        )
        await session.commit()
        return OrchestratorResult(
            channel=msg.channel,
            intent=IntentType.INQUIRY,
            ai_paused=True,
            approval_reason="Cô đang trực tiếp chat với khách (AI tạm dừng)",
            model_used="human-takeover-paused",
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )

    masked_input = mask_pii(msg.text)

    # 2. Tier 1: Local ML filter for Facebook Live engagement noise ($0 LLM cost!)
    if msg.channel == ChannelType.FB_LIVE and not msg.image_bytes:
        skip, ml_conf = local_comment_filter.should_skip_llm(msg.text)
        if skip:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            session.add(
                AiTrace(
                    channel=str(msg.channel),
                    intent=str(IntentType.ENGAGEMENT),
                    model_used="ml-tfidf-local",
                    skipped_by_ml=True,
                    latency_ms=latency_ms,
                    masked_input=masked_input,
                    confidence=ml_conf,
                )
            )
            await session.commit()
            return OrchestratorResult(
                channel=msg.channel,
                intent=IntentType.ENGAGEMENT,
                skipped_by_ml_filter=True,
                confidence=ml_conf,
                model_used="ml-tfidf-local",
                latency_ms=latency_ms,
            )

    # 3. Guardrails: Prompt injection, complaints, returns, or bargaining -> Human-in-the-loop
    escalate, esc_reason = needs_human_escalation(msg.text)
    if not escalate and msg.text:
        dec_escalate, _ = await gemini_service.decide_routing(msg.text)
        if dec_escalate:
            escalate = True
            esc_reason = "Gemini Decision 2 đánh giá cần cô duyệt trực tiếp"

    if escalate:
        draft_reply = (
            f"Dạ em cảm ơn {customer.name} đã nhắn tin cho Áo thun Lê Lan ạ. "
            "Trường hợp này em xin chuyển ngay sang cô Lan trực tiếp hỗ trợ mình chu đáo nhất nhé!"
        )
        latency_ms = int((time.perf_counter() - t0) * 1000)
        session.add(
            Message(
                conversation_id=conv.id,
                external_mid=msg.external_mid,
                sender="customer",
                content=msg.text,
                masked_content=masked_input,
                has_image=bool(msg.image_bytes),
                intent=str(IntentType.COMPLAINT),
                confidence=0.95,
                needs_approval=True,
                approval_reason=esc_reason,
                suggested_reply=draft_reply,
            )
        )
        session.add(
            AiTrace(
                channel=str(msg.channel),
                intent=str(IntentType.COMPLAINT),
                model_used="guardrail-escalate",
                latency_ms=latency_ms,
                masked_input=masked_input,
                confidence=0.95,
            )
        )
        await session.commit()
        return OrchestratorResult(
            channel=msg.channel,
            intent=IntentType.COMPLAINT,
            needs_approval=True,
            approval_reason=esc_reason,
            auto_reply_allowed=False,
            suggested_reply=draft_reply,
            confidence=0.95,
            model_used="guardrail-escalate",
            latency_ms=latency_ms,
        )

    total_meta = LlmCallMeta(model="demo-fallback")
    catalog_summary = await _get_catalog_summary(session)

    # 4. Multimodal image path (Zalo/Messenger screenshot of shirt OR bank transfer receipt)
    if msg.image_bytes:
        bill_info, image_reply, img_meta = await gemini_service.analyze_image(
            image_bytes=msg.image_bytes,
            mime_type=msg.image_mime_type or "image/jpeg",
            user_text=msg.text,
            catalog_summary=catalog_summary,
        )
        total_meta = img_meta
        order_id: int | None = None
        if bill_info.is_bank_receipt:
            # Find latest open order for this customer to reconcile transfer amount
            latest_order = (
                await session.execute(
                    select(Order)
                    .where(Order.customer_id == customer.id, Order.status.in_(["reserved", "confirmed"]))
                    .order_by(Order.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_order and bill_info.amount_vnd and bill_info.amount_vnd >= latest_order.total_vnd:
                await mark_order_paid(session, latest_order.id, bill_amount_vnd=bill_info.amount_vnd)
                order_id = latest_order.id
                reply = (
                    f"Dạ shop đã nhận được ảnh chuyển khoản {bill_info.amount_vnd:,}đ "
                    f"cho đơn {latest_order.order_code} rồi ạ! Cô sẽ kiểm tra tài khoản và gửi hàng sớm cho mình nhé ❤️"
                )
            else:
                amt = f"{bill_info.amount_vnd:,}đ" if bill_info.amount_vnd else "chưa đọc rõ số tiền"
                reply = f"Dạ em đã nhận ảnh chuyển khoản ({amt}), để cô Lan kiểm tra đối chiếu và xác nhận ngay cho mình nhé ạ!"

            latency_ms = int((time.perf_counter() - t0) * 1000)
            session.add(
                Message(
                    conversation_id=conv.id,
                    external_mid=msg.external_mid,
                    sender="customer",
                    content=msg.text or "[Ảnh chuyển khoản]",
                    masked_content=masked_input or "[Ảnh chuyển khoản]",
                    has_image=True,
                    intent=str(IntentType.PAYMENT_BILL),
                    confidence=bill_info.confidence,
                    needs_approval=True,
                    approval_reason="Xác nhận ảnh chuyển khoản ngân hàng — cô kiểm tra lại số dư",
                    suggested_reply=reply,
                )
            )
            session.add(
                AiTrace(
                    channel=str(msg.channel),
                    intent=str(IntentType.PAYMENT_BILL),
                    model_used=total_meta.model,
                    latency_ms=latency_ms,
                    input_tokens=total_meta.input_tokens,
                    output_tokens=total_meta.output_tokens,
                    estimated_cost_usd=total_meta.estimated_cost_usd,
                    masked_input="[IMAGE_BILL] " + masked_input,
                    confidence=bill_info.confidence,
                )
            )
            await session.commit()
            return OrchestratorResult(
                channel=msg.channel,
                intent=IntentType.PAYMENT_BILL,
                needs_approval=True,
                approval_reason="Xác nhận ảnh chuyển khoản ngân hàng",
                auto_reply_allowed=False,
                suggested_reply=reply,
                order_id=order_id,
                bill_info=bill_info,
                confidence=bill_info.confidence,
                model_used=total_meta.model,
                latency_ms=latency_ms,
                estimated_cost_usd=total_meta.estimated_cost_usd,
            )

        # Product image matching via Multimodal Embedding + Vision response
        img_emb = await gemini_service.embed_image(msg.image_bytes, msg.image_mime_type or "image/jpeg")
        hits = await hybrid_search(session, msg.text or "ao thun", query_embedding=img_emb, top_k=3)
        matched_skus = [h.ref_id for h in hits if h.kind == "product"]
        latency_ms = int((time.perf_counter() - t0) * 1000)
        session.add(
            Message(
                conversation_id=conv.id,
                external_mid=msg.external_mid,
                sender="customer",
                content=msg.text or "[Ảnh mẫu áo]",
                masked_content=masked_input or "[Ảnh mẫu áo]",
                has_image=True,
                intent=str(IntentType.INQUIRY),
                confidence=0.88,
                needs_approval=msg.channel != ChannelType.ZALO_COPILOT,
                approval_reason="Khách gửi ảnh hỏi mẫu áo",
                suggested_reply=image_reply,
            )
        )
        session.add(
            AiTrace(
                channel=str(msg.channel),
                intent=str(IntentType.INQUIRY),
                model_used=total_meta.model,
                latency_ms=latency_ms,
                input_tokens=total_meta.input_tokens,
                output_tokens=total_meta.output_tokens,
                estimated_cost_usd=total_meta.estimated_cost_usd,
                masked_input="[IMAGE_PRODUCT] " + masked_input,
                confidence=0.88,
            )
        )
        await session.commit()
        return OrchestratorResult(
            channel=msg.channel,
            intent=IntentType.INQUIRY,
            needs_approval=msg.channel == ChannelType.FB_MESSENGER,
            auto_reply_allowed=False,
            suggested_reply=image_reply,
            matched_products=matched_skus,
            confidence=0.88,
            model_used=total_meta.model,
            latency_ms=latency_ms,
            estimated_cost_usd=total_meta.estimated_cost_usd,
        )

    # 5. Tier 2: Semantic Cache check for repeated general FAQs (zero LLM cost)
    query_emb = await gemini_service.embed_text(msg.text)
    cached_reply = await lookup_semantic_cache(session, msg.text, query_embedding=query_emb)
    if cached_reply and not extract_vn_phone(msg.text):
        latency_ms = int((time.perf_counter() - t0) * 1000)
        within_24h = FacebookMessengerAdapter.is_within_24h_window(conv.last_customer_msg_at)
        session.add(
            Message(
                conversation_id=conv.id,
                external_mid=msg.external_mid,
                sender="customer",
                content=msg.text,
                masked_content=masked_input,
                intent=str(IntentType.INQUIRY),
                confidence=0.96,
                suggested_reply=cached_reply,
            )
        )
        session.add(
            AiTrace(
                channel=str(msg.channel),
                intent=str(IntentType.INQUIRY),
                model_used="semantic-cache",
                cache_hit=True,
                latency_ms=latency_ms,
                masked_input=masked_input,
                confidence=0.96,
            )
        )
        await session.commit()
        return OrchestratorResult(
            channel=msg.channel,
            intent=IntentType.INQUIRY,
            cache_hit=True,
            auto_reply_allowed=(msg.channel == ChannelType.FB_MESSENGER and within_24h),
            suggested_reply=cached_reply,
            confidence=0.96,
            model_used="semantic-cache",
            latency_ms=latency_ms,
        )

    # 6. Tier 3: Structured Order & Intent Extraction
    extracted, ext_meta = await gemini_service.extract_order(msg.text, catalog_summary)
    intent = IntentType(extracted.intent)
    total_meta = ext_meta
    warnings: list[str] = []
    order: Order | None = None
    order_context = ""
    private_reply_text: str | None = None

    if extracted.phone and not customer.phone:
        customer.phone = extracted.phone
    if extracted.address:
        customer.address = extracted.address

    # Case: Customer sends address/phone on Messenger for their open livestream order
    if intent == IntentType.ADDRESS_INFO or (extracted.address and not extracted.items):
        open_order = (
            await session.execute(
                select(Order)
                .where(Order.customer_id == customer.id, Order.status == "reserved")
                .order_by(Order.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if open_order:
            if extracted.phone:
                open_order.phone = extracted.phone
            if extracted.address:
                open_order.address = extracted.address
            order = open_order
            order_context = (
                f"Đã cập nhật thông tin giao hàng cho đơn {open_order.order_code} "
                f"(tổng {open_order.total_vnd:,}đ)."
            )

    # Case: Order placement / merging -> transactional stock reservation
    if intent == IntentType.ORDER and extracted.items:
        order, warnings = await reserve_and_create_order(
            session,
            customer=customer,
            channel=str(msg.channel),
            items=extracted.items,
            phone=extracted.phone or phone,
            address=extracted.address,
            merge_with_existing=True,
            note=f"Từ {msg.channel}",
        )
        if order:
            items_txt = ", ".join(
                f"{it.quantity}x {it.product_code} ({it.color} size {it.size})"
                for it in order.items
            )
            order_context = f"Đã giữ kho đơn {order.order_code}: {items_txt} — Tổng {order.total_vnd:,}đ."
            # FB Live Private Reply when customer forgot phone/address in public comment!
            if msg.channel == ChannelType.FB_LIVE and (not order.phone or not order.address):
                private_reply_text = (
                    f"Chào {customer.name}, shop Áo thun Lê Lan đã giữ cho mình đơn {order.order_code} "
                    f"({items_txt}, tổng {order.total_vnd:,}đ) rồi ạ. "
                    "Chị nhắn giúp em SĐT và địa chỉ nhận hàng tại đây để shop lên đơn gửi sớm nhé!"
                )
        elif warnings:
            order_context = "Lưu ý tồn kho: " + " ".join(warnings)

    # 7. Tier 4: Hybrid RAG + Grounded Reply Generation
    rag_hits = await hybrid_search(session, msg.text, query_embedding=query_emb, top_k=4)
    matched_products = [h.ref_id for h in rag_hits if h.kind == "product"]
    use_agent = intent in {IntentType.CANCEL_OR_CHANGE} or bool(warnings)
    suggested_reply, reply_meta = await gemini_service.generate_grounded_reply(
        customer_name=customer.name,
        user_text=msg.text,
        rag_hits=rag_hits,
        order_context=order_context,
        previous_interaction_id=conv.gemini_last_interaction_id
        if msg.channel == ChannelType.FB_MESSENGER
        else None,
        use_agent_model=use_agent,
    )
    if reply_meta.interaction_id:
        conv.gemini_last_interaction_id = reply_meta.interaction_id

    total_meta.input_tokens += reply_meta.input_tokens
    total_meta.output_tokens += reply_meta.output_tokens
    if reply_meta.model != "demo-fallback":
        total_meta.model = reply_meta.model

    # Cache clean general FAQ answers (no personal order, no warnings)
    if intent == IntentType.INQUIRY and not order and not warnings and not matched_products:
        await store_semantic_cache(session, msg.text, suggested_reply, query_emb)

    # 8. Decide Auto-Reply vs Human-in-the-loop approval
    within_24h = FacebookMessengerAdapter.is_within_24h_window(conv.last_customer_msg_at)
    needs_approval = bool(warnings) or (
        extracted.confidence < settings.auto_reply_confidence_threshold
        and intent != IntentType.ORDER
    ) or (intent == IntentType.CANCEL_OR_CHANGE)
    approval_reason = (
        "; ".join(warnings)
        if warnings
        else ("Khách yêu cầu hủy/đổi đơn — cần cô duyệt" if intent == IntentType.CANCEL_OR_CHANGE else None)
    )
    auto_reply_allowed = (
        msg.channel == ChannelType.FB_MESSENGER
        and within_24h
        and not needs_approval
        and extracted.confidence >= settings.auto_reply_confidence_threshold
    )

    latency_ms = int((time.perf_counter() - t0) * 1000)
    session.add(
        Message(
            conversation_id=conv.id,
            external_mid=msg.external_mid,
            sender="customer",
            content=msg.text,
            masked_content=masked_input,
            intent=str(intent),
            confidence=extracted.confidence,
            needs_approval=needs_approval,
            approval_reason=approval_reason,
            suggested_reply=suggested_reply,
        )
    )
    session.add(
        AiTrace(
            channel=str(msg.channel),
            intent=str(intent),
            model_used=total_meta.model,
            latency_ms=latency_ms,
            input_tokens=total_meta.input_tokens,
            output_tokens=total_meta.output_tokens,
            estimated_cost_usd=total_meta.estimated_cost_usd,
            masked_input=masked_input,
            confidence=extracted.confidence,
        )
    )
    await session.commit()

    return OrchestratorResult(
        channel=msg.channel,
        intent=intent,
        needs_approval=needs_approval,
        approval_reason=approval_reason,
        auto_reply_allowed=auto_reply_allowed,
        suggested_reply=suggested_reply,
        private_reply_text=private_reply_text,
        order_id=order.id if order else None,
        matched_products=matched_products,
        confidence=extracted.confidence,
        model_used=total_meta.model,
        latency_ms=latency_ms,
        estimated_cost_usd=total_meta.estimated_cost_usd,
        warnings=warnings,
    )
