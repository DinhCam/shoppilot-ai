"""Server-rendered Jinja2 dashboard routes tailored for mobile & desktop shop owners."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import AiTrace, Message, Order, Product
from app.db.session import get_db

router = APIRouter(tags=["web"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    tab: str = Query(default="live"),
    db: AsyncSession = Depends(get_db),
) -> HTMLResponse:
    settings = get_settings()
    valid_tabs = {"live", "zalo", "messenger", "inventory", "approvals", "metrics"}
    active_tab = tab if tab in valid_tabs else "live"

    orders = (
        await db.execute(select(Order).order_by(Order.created_at.desc()).limit(50))
    ).scalars().all()
    products = (await db.execute(select(Product).order_by(Product.code))).scalars().all()
    approvals = (
        await db.execute(
            select(Message)
            .where(Message.needs_approval.is_(True))
            .order_by(Message.created_at.desc())
            .limit(30)
        )
    ).scalars().all()
    messenger_msgs = (
        await db.execute(
            select(Message)
            .order_by(Message.created_at.desc())
            .limit(25)
        )
    ).scalars().all()
    traces = (
        await db.execute(select(AiTrace).order_by(AiTrace.created_at.desc()).limit(50))
    ).scalars().all()

    total_traces = len(traces)
    ml_skipped = sum(1 for t in traces if t.skipped_by_ml)
    cache_hits = sum(1 for t in traces if t.cache_hit)
    latencies = sorted(t.latency_ms for t in traces)
    metrics = {
        "total_events": total_traces,
        "ml_filtered_count": ml_skipped,
        "ml_filtered_pct": round(100.0 * ml_skipped / total_traces, 1) if total_traces else 0.0,
        "cache_hits": cache_hits,
        "avg_latency_ms": int(sum(latencies) / total_traces) if total_traces else 0,
        "p95_latency_ms": latencies[int(0.95 * (total_traces - 1))] if total_traces else 0,
        "total_cost_usd": round(sum(t.estimated_cost_usd for t in traces), 6),
        "revenue_vnd": sum(o.total_vnd for o in orders if o.status != "cancelled"),
        "active_orders": sum(1 for o in orders if o.status != "cancelled"),
    }

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "shop_name": settings.shop_name,
            "gemini_live": settings.has_gemini_key,
            "active_tab": active_tab,
            "orders": orders,
            "products": products,
            "approvals": approvals,
            "approval_count": len(approvals),
            "recent_messages": messenger_msgs,
            "traces": traces,
            "metrics": metrics,
        },
    )
