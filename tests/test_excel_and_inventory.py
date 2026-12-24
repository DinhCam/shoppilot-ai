"""Tests for Excel import/export and transactional inventory reservations."""

import pytest

from app.schemas.domain import ExtractedOrderItem
from app.services.excel_service import (
    export_orders_to_xlsx,
    generate_inventory_template_xlsx,
    import_inventory_from_xlsx,
)
from app.services.inventory_service import (
    cancel_order,
    check_inventory,
    confirm_order,
    find_or_create_customer,
    reserve_and_create_order,
)


@pytest.mark.asyncio
async def test_excel_template_import_and_inventory_check(db_session):
    xlsx_bytes = generate_inventory_template_xlsx()
    res = await import_inventory_from_xlsx(db_session, xlsx_bytes)
    assert res["imported_products"] == 2
    assert res["updated_variants"] == 3

    inv = await check_inventory(db_session, "AT20", color="Trắng Sọc Đen", size="M")
    assert inv["found"] is True
    assert inv["variants"][0]["available_qty"] == 15


@pytest.mark.asyncio
async def test_reserve_confirm_cancel_prevents_overselling(db_session):
    customer = await find_or_create_customer(db_session, external_fb_id="fb_stock_test", name="Lan")
    # AT05 Xanh Rêu XL has stock_qty = 4 in seed
    order, warnings = await reserve_and_create_order(
        db_session,
        customer=customer,
        channel="fb_live",
        items=[ExtractedOrderItem(product_code="AT05", color="Xanh Rêu", size="XL", quantity=3)],
    )
    assert order is not None
    assert not warnings

    # Second customer tries to buy 2 more when only 1 is left -> blocked!
    customer2 = await find_or_create_customer(db_session, external_fb_id="fb_stock_test_2", name="Hoa")
    order2, warnings2 = await reserve_and_create_order(
        db_session,
        customer=customer2,
        channel="fb_live",
        items=[ExtractedOrderItem(product_code="AT05", color="Xanh Rêu", size="XL", quantity=2)],
    )
    assert order2 is None
    assert any("chỉ còn 1" in w for w in warnings2)

    # Confirm deducts real stock; cancel returns it
    confirmed = await confirm_order(db_session, order.id)
    assert confirmed.status == "confirmed"
    inv_after_confirm = await check_inventory(db_session, "AT05", color="Xanh Rêu", size="XL")
    assert inv_after_confirm["variants"][0]["stock_qty"] == 1

    cancelled = await cancel_order(db_session, order.id)
    assert cancelled.status == "cancelled"
    inv_after_cancel = await check_inventory(db_session, "AT05", color="Xanh Rêu", size="XL")
    assert inv_after_cancel["variants"][0]["stock_qty"] == 4


@pytest.mark.asyncio
async def test_export_orders_excel(db_session):
    customer = await find_or_create_customer(
        db_session, external_fb_id="fb_exp_1", name="Chị Vy", phone="0912345678"
    )
    await reserve_and_create_order(
        db_session,
        customer=customer,
        channel="fb_live",
        items=[ExtractedOrderItem(product_code="AT01", color="Trắng", size="M", quantity=2)],
        phone="0912345678",
    )
    content = await export_orders_to_xlsx(db_session)
    assert len(content) > 1000
    assert content[:2] == b"PK"  # Valid .xlsx ZIP header
