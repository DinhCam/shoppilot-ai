"""REST APIs for simulators, Zalo 1-click Copilot, orders, Excel sync, SSE, and metrics."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.orchestrator import process_incoming_message
from app.channels.zalo_copilot import ZaloCopilotAdapter
from app.core.config import get_settings
from app.core.queue import event_queue
from app.db.models import AiTrace, Message, Order, Product
from app.db.session import get_db
from app.schemas.domain import ChannelType, OrchestratorResult, UnifiedMessage
from app.services.excel_service import (
    export_orders_to_xlsx,
    generate_inventory_template_xlsx,
    import_inventory_from_xlsx,
)
from app.services.inventory_service import cancel_order, confirm_order, mark_order_paid

router = APIRouter(prefix="/api", tags=["api"])
zalo_adapter = ZaloCopilotAdapter()


class SimulateMessageRequest(BaseModel):
    customer_name: str = "Chị Ngọc Anh"
    external_user_id: str = "fb_demo_001"
    text: str
    is_echo: bool = False


@router.get("/health")
async def health_check() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "shop": settings.shop_name,
        "gemini_mode": "live" if settings.has_gemini_key else "demo-fallback",
        "database": "sqlite" if settings.database_url.startswith("sqlite") else "postgresql",
    }


@router.post("/simulate/fb-live", response_model=OrchestratorResult)
async def simulate_fb_live_comment(
    payload: SimulateMessageRequest,
    db: AsyncSession = Depends(get_db),
) -> OrchestratorResult:
    msg = UnifiedMessage(
        channel=ChannelType.FB_LIVE,
        external_user_id=payload.external_user_id,
        customer_name=payload.customer_name,
        external_thread_id=payload.external_user_id,
        text=payload.text,
    )
    result = await process_incoming_message(db, msg)
    await event_queue.broadcast({"type": "live_comment", "customer": payload.customer_name, "result": result.model_dump(mode="json")})
    return result


@router.post("/simulate/messenger", response_model=OrchestratorResult)
async def simulate_messenger_message(
    payload: SimulateMessageRequest,
    db: AsyncSession = Depends(get_db),
) -> OrchestratorResult:
    msg = UnifiedMessage(
        channel=ChannelType.FB_MESSENGER,
        external_user_id=payload.external_user_id,
        customer_name=payload.customer_name,
        external_thread_id=payload.external_user_id,
        text=payload.text,
        is_echo=payload.is_echo,
    )
    result = await process_incoming_message(db, msg)
    await event_queue.broadcast({"type": "messenger", "customer": payload.customer_name, "result": result.model_dump(mode="json")})
    return result


@router.post("/zalo-copilot", response_model=OrchestratorResult)
async def zalo_copilot_assist(
    customer_name: str = Form(default="Khách Zalo"),
    phone: str = Form(default=""),
    text: str = Form(default=""),
    image: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
) -> OrchestratorResult:
    image_bytes: bytes | None = None
    image_mime: str | None = None
    if image and image.filename:
        image_bytes = await image.read()
        image_mime = image.content_type or "image/jpeg"

    if not text.strip() and not image_bytes:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tin nhắn hoặc dán ảnh từ Zalo.")

    msgs = zalo_adapter.parse_events(
        {
            "customer_name": customer_name,
            "phone": phone,
            "text": text,
            "image_bytes": image_bytes,
            "image_mime_type": image_mime,
        }
    )
    return await process_incoming_message(db, msgs[0])


@router.post("/orders/{order_id}/confirm")
async def api_confirm_order(order_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    order = await confirm_order(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Không tìm thấy đơn hàng")
    return {"status": order.status, "order_code": order.order_code}


@router.post("/orders/{order_id}/paid")
async def api_mark_paid(order_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    order = await mark_order_paid(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Không tìm thấy đơn hàng")
    return {"status": order.status, "payment_status": order.payment_status}


@router.post("/orders/{order_id}/cancel")
async def api_cancel_order(order_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    order = await cancel_order(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Không tìm thấy đơn hàng")
    return {"status": order.status, "order_code": order.order_code}


@router.post("/approvals/{message_id}/approve")
async def api_approve_message(message_id: int, db: AsyncSession = Depends(get_db)) -> dict:
    msg = await db.get(Message, message_id)
    if not msg:
        raise HTTPException(status_code=404, detail="Không tìm thấy tin nhắn cần duyệt")
    msg.needs_approval = False
    msg.approved_at = datetime.utcnow()
    await db.commit()
    return {"status": "approved", "message_id": message_id}


@router.get("/excel/template")
async def download_excel_template() -> Response:
    content = generate_inventory_template_xlsx()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="mau_kho_ao_thun_le_lan.xlsx"'},
    )


@router.post("/excel/import")
async def upload_inventory_excel(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Vui lòng tải lên file Excel định dạng .xlsx")
    data = await file.read()
    return await import_inventory_from_xlsx(db, data)


@router.get("/excel/export-orders")
async def download_orders_excel(db: AsyncSession = Depends(get_db)) -> Response:
    content = await export_orders_to_xlsx(db)
    filename = f"don_hang_le_lan_{datetime.utcnow().strftime('%Y%m%d')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/products")
async def list_products(db: AsyncSession = Depends(get_db)) -> list[dict]:
    products = (await db.execute(select(Product).order_by(Product.code))).scalars().all()
    return [
        {
            "code": p.code,
            "name": p.name,
            "fabric": p.fabric,
            "price_vnd": p.price_vnd,
            "variants": [
                {
                    "color": v.color,
                    "size": v.size,
                    "stock_qty": v.stock_qty,
                    "reserved_qty": v.reserved_qty,
                    "available_qty": v.available_qty,
                }
                for v in p.variants
            ],
        }
        for p in products
    ]


@router.get("/metrics")
async def observability_metrics(db: AsyncSession = Depends(get_db)) -> dict:
    traces = (await db.execute(select(AiTrace).order_by(AiTrace.created_at.desc()))).scalars().all()
    orders = (await db.execute(select(Order).where(Order.status != "cancelled"))).scalars().all()
    total = len(traces)
    ml_skipped = sum(1 for t in traces if t.skipped_by_ml)
    cache_hits = sum(1 for t in traces if t.cache_hit)
    latencies = sorted(t.latency_ms for t in traces)
    p95 = latencies[int(0.95 * (total - 1))] if total else 0
    avg_lat = int(sum(latencies) / total) if total else 0
    total_cost = sum(t.estimated_cost_usd for t in traces)
    revenue_vnd = sum(o.total_vnd for o in orders)
    return {
        "total_events": total,
        "ml_filtered_count": ml_skipped,
        "ml_filtered_pct": round(100.0 * ml_skipped / total, 1) if total else 0.0,
        "cache_hits": cache_hits,
        "cache_hit_pct": round(100.0 * cache_hits / total, 1) if total else 0.0,
        "avg_latency_ms": avg_lat,
        "p95_latency_ms": p95,
        "total_estimated_cost_usd": round(total_cost, 6),
        "active_orders_count": len(orders),
        "estimated_revenue_vnd": revenue_vnd,
    }


@router.get("/events/stream")
async def sse_live_events() -> StreamingResponse:
    """Server-Sent Events stream for realtime Live Dashboard updates."""

    async def event_generator():
        q = event_queue.subscribe()
        try:
            yield "event: connected\ndata: {}\n\n"
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), timeout=20.0)
                    yield f"event: message\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            event_queue.unsubscribe(q)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
