"""Transactional inventory & order management service (prevents overselling)."""

from __future__ import annotations

import unicodedata
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Customer, Order, OrderItem, Product, ProductVariant
from app.schemas.domain import ExtractedOrderItem


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def _generate_order_code(order_id_hint: int) -> str:
    today = datetime.utcnow().strftime("%y%m%d")
    return f"LL-{today}-{order_id_hint:04d}"


async def find_or_create_customer(
    session: AsyncSession,
    *,
    external_fb_id: str | None = None,
    name: str = "Khách hàng",
    phone: str | None = None,
    address: str | None = None,
) -> Customer:
    """Resolve cross-channel customer identity by FB ID or phone number."""
    customer: Customer | None = None
    if external_fb_id:
        customer = (
            await session.execute(select(Customer).where(Customer.external_fb_id == external_fb_id))
        ).scalar_one_or_none()
    if customer is None and phone:
        customer = (
            await session.execute(select(Customer).where(Customer.phone == phone))
        ).scalar_one_or_none()

    if customer is None:
        customer = Customer(
            external_fb_id=external_fb_id,
            name=name or "Khách hàng",
            phone=phone,
            address=address,
        )
        session.add(customer)
        await session.flush()
    else:
        if name and customer.name == "Khách hàng":
            customer.name = name
        if phone and not customer.phone:
            customer.phone = phone
        if address:
            customer.address = address
        if external_fb_id and not customer.external_fb_id:
            customer.external_fb_id = external_fb_id
        await session.flush()
    return customer


async def check_inventory(
    session: AsyncSession,
    product_code: str,
    color: str | None = None,
    size: str | None = None,
) -> dict:
    """Return exact stock availability from SQL (ground truth — never hallucinated)."""
    code = product_code.strip().upper()
    product = (
        await session.execute(select(Product).where(Product.code == code))
    ).scalar_one_or_none()
    if not product:
        return {"found": False, "product_code": code, "variants": []}

    variants_out = []
    for v in product.variants:
        if color and _norm(color) not in _norm(v.color) and _norm(v.color) not in _norm(color):
            continue
        if size and v.size.upper() != size.strip().upper():
            continue
        variants_out.append(
            {
                "variant_id": v.id,
                "color": v.color,
                "size": v.size,
                "stock_qty": v.stock_qty,
                "reserved_qty": v.reserved_qty,
                "available_qty": v.available_qty,
            }
        )
    return {
        "found": True,
        "product_code": product.code,
        "name": product.name,
        "fabric": product.fabric,
        "price_vnd": product.price_vnd,
        "variants": variants_out,
        "all_available_summary": [
            f"{v.color} size {v.size} (còn {v.available_qty})"
            for v in product.variants
            if v.available_qty > 0
        ],
    }


async def reserve_and_create_order(
    session: AsyncSession,
    *,
    customer: Customer,
    channel: str,
    items: list[ExtractedOrderItem],
    phone: str | None = None,
    address: str | None = None,
    merge_with_existing: bool = True,
    note: str = "",
) -> tuple[Order | None, list[str]]:
    """Atomically reserve stock and create or merge a customer's open order."""
    warnings: list[str] = []
    resolved_rows: list[tuple[Product, ProductVariant, int]] = []

    for req in items:
        if not req.product_code:
            warnings.append("Chưa xác định được mã áo cụ thể.")
            continue
        code = req.product_code.strip().upper()
        product = (
            await session.execute(select(Product).where(Product.code == code))
        ).scalar_one_or_none()
        if not product:
            warnings.append(f"Không tìm thấy mã áo {code} trong kho.")
            continue

        # Match color & size flexibly
        matched_variant: ProductVariant | None = None
        candidates = product.variants
        if req.color:
            color_matches = [
                v
                for v in candidates
                if _norm(req.color) in _norm(v.color) or _norm(v.color) in _norm(req.color)
            ]
            if color_matches:
                candidates = color_matches
            else:
                warnings.append(f"Mã {code} không có màu '{req.color}'.")
                continue

        if req.size:
            size_matches = [v for v in candidates if v.size.upper() == req.size.strip().upper()]
            if size_matches:
                matched_variant = size_matches[0]
            else:
                avail = ", ".join(f"{v.color}-{v.size}" for v in product.variants if v.available_qty > 0)
                warnings.append(f"Mã {code} hết size {req.size.upper()} (hiện còn: {avail or 'hết hàng'}).")
                continue
        elif len(candidates) == 1:
            matched_variant = candidates[0]
        else:
            avail_sizes = sorted({v.size for v in candidates if v.available_qty > 0})
            warnings.append(
                f"Khách chưa chọn size cho mã {code} (còn size: {', '.join(avail_sizes) or 'hết'})."
            )
            continue

        if matched_variant.available_qty < req.quantity:
            warnings.append(
                f"Mã {code} {matched_variant.color} size {matched_variant.size} chỉ còn "
                f"{matched_variant.available_qty} cái (khách đặt {req.quantity})."
            )
            continue

        resolved_rows.append((product, matched_variant, req.quantity))

    if not resolved_rows:
        return None, warnings

    # Optionally merge into an open reserved order of the same customer from today
    order: Order | None = None
    if merge_with_existing:
        order = (
            await session.execute(
                select(Order)
                .where(Order.customer_id == customer.id, Order.status == "reserved")
                .order_by(Order.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if order is None:
        count = len((await session.execute(select(Order.id))).scalars().all()) + 1
        order = Order(
            order_code=_generate_order_code(count),
            customer_id=customer.id,
            channel=channel,
            status="reserved",
            total_vnd=0,
            phone=phone or customer.phone,
            address=address or customer.address,
            note=note,
        )
        session.add(order)
        await session.flush()
    else:
        if phone:
            order.phone = phone
        if address:
            order.address = address
        if note:
            order.note = f"{order.note}; {note}".strip("; ")

    for product, variant, qty in resolved_rows:
        variant.reserved_qty += qty
        session.add(
            OrderItem(
                order_id=order.id,
                variant_id=variant.id,
                product_code=product.code,
                color=variant.color,
                size=variant.size,
                quantity=qty,
                unit_price_vnd=product.price_vnd,
            )
        )
        order.total_vnd += product.price_vnd * qty

    await session.commit()
    await session.refresh(order)
    return order, warnings


async def confirm_order(session: AsyncSession, order_id: int) -> Order | None:
    """Confirm a reserved order: deduct real stock_qty and release reserved_qty."""
    order = await session.get(Order, order_id)
    if not order:
        return None
    if order.status == "reserved":
        for item in order.items:
            if item.variant_id:
                variant = await session.get(ProductVariant, item.variant_id)
                if variant:
                    variant.stock_qty = max(0, variant.stock_qty - item.quantity)
                    variant.reserved_qty = max(0, variant.reserved_qty - item.quantity)
        order.status = "confirmed"
        await session.commit()
        await session.refresh(order)
    return order


async def cancel_order(session: AsyncSession, order_id: int) -> Order | None:
    """Cancel an order and return stock back to inventory."""
    order = await session.get(Order, order_id)
    if not order or order.status == "cancelled":
        return order
    for item in order.items:
        if item.variant_id:
            variant = await session.get(ProductVariant, item.variant_id)
            if variant:
                if order.status == "reserved":
                    variant.reserved_qty = max(0, variant.reserved_qty - item.quantity)
                elif order.status in {"confirmed", "paid"}:
                    variant.stock_qty += item.quantity
    order.status = "cancelled"
    await session.commit()
    await session.refresh(order)
    return order


async def mark_order_paid(
    session: AsyncSession, order_id: int, bill_amount_vnd: int | None = None
) -> Order | None:
    """Mark order as paid (confirming reservation if needed)."""
    order = await confirm_order(session, order_id)
    if not order:
        return None
    order.status = "paid"
    order.payment_status = "paid_verified"
    if bill_amount_vnd is not None:
        order.bill_amount_vnd = bill_amount_vnd
    await session.commit()
    await session.refresh(order)
    return order
