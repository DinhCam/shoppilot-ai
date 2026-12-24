"""Excel (.xlsx) import/export service tailored for shop owners used to Excel/notebooks."""

from __future__ import annotations

from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order, Product, ProductVariant


def generate_inventory_template_xlsx() -> bytes:
    """Generate a friendly Vietnamese Excel template for importing T-shirt inventory."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Kho_Ao_Thun"

    headers = ["Ma_Ao", "Ten_San_Pham", "Chat_Vai", "Mau_Sac", "Size", "Gia_VND", "Ton_Kho", "Mo_Ta"]
    ws.append(headers)
    header_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    sample_rows = [
        ["AT20", "Áo thun cotton cổ tròn sọc ngang", "Cotton 2 chiều", "Trắng Sọc Đen", "M", 145000, 15, "Form suông trẻ trung"],
        ["AT20", "Áo thun cotton cổ tròn sọc ngang", "Cotton 2 chiều", "Trắng Sọc Đen", "L", 145000, 12, "Form suông trẻ trung"],
        ["AT21", "Áo thun nữ cổ vuông tay lỡ", "Cotton lạnh co giãn", "Đen", "M", 135000, 20, "Tôn dáng, mát da"],
    ]
    for row in sample_rows:
        ws.append(row)

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def import_inventory_from_xlsx(session: AsyncSession, content: bytes) -> dict:
    """Import or upsert products and size/color variants from an Excel (.xlsx) file."""
    wb = load_workbook(filename=BytesIO(content), data_only=True)
    ws = wb.active

    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        return {"imported_products": 0, "updated_variants": 0, "skipped_rows": 0}

    imported_products = 0
    updated_variants = 0
    skipped_rows = 0

    for row in rows[1:]:
        if not row or not row[0]:
            skipped_rows += 1
            continue
        code = str(row[0]).strip().upper()
        name = str(row[1] or f"Áo thun {code}").strip()
        fabric = str(row[2] or "Cotton 100%").strip()
        color = str(row[3] or "Mặc định").strip()
        size = str(row[4] or "Freesize").strip().upper()
        try:
            price_vnd = int(float(row[5] or 0))
            stock_qty = int(float(row[6] or 0))
        except (TypeError, ValueError):
            skipped_rows += 1
            continue
        description = str(row[7] or "").strip() if len(row) > 7 else ""

        product = (
            await session.execute(select(Product).where(Product.code == code))
        ).scalar_one_or_none()
        if product is None:
            product = Product(
                code=code,
                name=name,
                fabric=fabric,
                price_vnd=price_vnd,
                description=description,
            )
            session.add(product)
            await session.flush()
            imported_products += 1
        else:
            product.name = name
            product.fabric = fabric
            if price_vnd > 0:
                product.price_vnd = price_vnd
            if description:
                product.description = description

        variant = (
            await session.execute(
                select(ProductVariant).where(
                    ProductVariant.product_id == product.id,
                    ProductVariant.color == color,
                    ProductVariant.size == size,
                )
            )
        ).scalar_one_or_none()
        if variant is None:
            session.add(
                ProductVariant(
                    product_id=product.id,
                    color=color,
                    size=size,
                    stock_qty=max(0, stock_qty),
                    reserved_qty=0,
                )
            )
        else:
            variant.stock_qty = max(0, stock_qty)
        updated_variants += 1

    await session.commit()
    return {
        "imported_products": imported_products,
        "updated_variants": updated_variants,
        "skipped_rows": skipped_rows,
    }


async def export_orders_to_xlsx(session: AsyncSession) -> bytes:
    """Export all active orders into a shipping-friendly Excel workbook (GHTK/GHN ready)."""
    orders = (
        await session.execute(
            select(Order).where(Order.status != "cancelled").order_by(Order.created_at.desc())
        )
    ).scalars().all()

    wb = Workbook()
    ws = wb.active
    ws.title = "Don_Hang_Le_Lan"

    headers = [
        "Ma_Don",
        "Ngay_Tao",
        "Kenh",
        "Ten_Khach",
        "SDT",
        "Dia_Chi",
        "Chi_Tiet_San_Pham",
        "Tong_Tien_VND",
        "Thu_Ho_COD_VND",
        "Trang_Thai",
        "Ghi_Chu",
    ]
    ws.append(headers)
    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for order in orders:
        items_desc = "; ".join(
            f"{it.product_code} ({it.color}/{it.size}) x{it.quantity}" for it in order.items
        )
        cod_amount = 0 if order.payment_status == "paid_verified" else order.total_vnd
        ws.append(
            [
                order.order_code,
                order.created_at.strftime("%Y-%m-%d %H:%M"),
                order.channel,
                order.customer.name if order.customer else "Khách hàng",
                order.phone or (order.customer.phone if order.customer else ""),
                order.address or (order.customer.address if order.customer else ""),
                items_desc,
                order.total_vnd,
                cod_amount,
                order.status,
                order.note,
            ]
        )

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
