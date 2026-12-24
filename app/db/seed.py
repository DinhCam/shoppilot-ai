"""Seed realistic sample catalog and shop policies for Áo thun Lê Lan."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Product, ProductVariant, ShopPolicy

SAMPLE_PRODUCTS = [
    {
        "code": "AT01",
        "name": "Áo thun cổ tròn basic Cotton 2 chiều",
        "description": "Áo thun trơn form suông dễ mặc đi làm đi chơi, không xù lông, thấm hút mồ hôi tốt.",
        "fabric": "100% Cotton 2 chiều 230gsm thoáng mát",
        "price_vnd": 129000,
        "variants": [
            ("Trắng", "M", 15),
            ("Trắng", "L", 12),
            ("Trắng", "XL", 8),
            ("Đen", "M", 18),
            ("Đen", "L", 14),
            ("Đen", "XL", 10),
            ("Be", "M", 9),
            ("Be", "L", 7),
        ],
    },
    {
        "code": "AT05",
        "name": "Áo thun oversize unisex in chữ ngực",
        "description": "Áo thun form rộng giấu dáng, che bụng tốt, phù hợp mặc cặp hoặc phối quần jean ống rộng.",
        "fabric": "Cotton 100% định lượng 250gsm đứng form",
        "price_vnd": 155000,
        "variants": [
            ("Đen", "M", 10),
            ("Đen", "L", 12),
            ("Đen", "XL", 6),
            ("Trắng", "M", 11),
            ("Trắng", "L", 9),
            ("Xanh Rêu", "L", 5),
            ("Xanh Rêu", "XL", 4),
        ],
    },
    {
        "code": "AT08",
        "name": "Áo thun polo nữ phối cổ lịch sự",
        "description": "Áo polo tay ngắn bo nhẹ, mặc đi làm công sở hoặc đi chơi rất sang, không nhăn.",
        "fabric": "Cá sấu cotton co giãn 4 chiều mát nhẹ",
        "price_vnd": 179000,
        "variants": [
            ("Hồng Phấn", "S", 8),
            ("Hồng Phấn", "M", 10),
            ("Hồng Phấn", "L", 6),
            ("Kem", "M", 12),
            ("Kem", "L", 9),
            ("Đen", "M", 7),
            ("Đen", "L", 8),
        ],
    },
    {
        "code": "AT12",
        "name": "Áo thun nữ cổ tim tôn dáng",
        "description": "Áo thun nữ cổ V nhẹ giúp gọn cổ, tôn dáng, chất vải mềm mịn mát da mặc mùa hè cực thích.",
        "fabric": "Cotton lạnh pha spandex co giãn 4 chiều",
        "price_vnd": 139000,
        "variants": [
            ("Đỏ Đô", "M", 9),
            ("Đỏ Đô", "L", 6),
            ("Trắng", "S", 10),
            ("Trắng", "M", 14),
            ("Đen", "M", 12),
            ("Đen", "L", 10),
            ("Đen", "XL", 5),
        ],
    },
    {
        "code": "AT18",
        "name": "Áo thun bigsize nam nữ 70-95kg",
        "description": "Áo thun ngoại cỡ siêu thoải mái cho người mập, vải dày dặn không lộ khuyết điểm.",
        "fabric": "Cotton 100% thấm hút mồ hôi",
        "price_vnd": 165000,
        "variants": [
            ("Đen", "XL", 12),
            ("Đen", "2XL", 10),
            ("Xám Tiêu", "XL", 8),
            ("Xám Tiêu", "2XL", 7),
            ("Xanh Than", "2XL", 9),
        ],
    },
]

SAMPLE_POLICIES = [
    {
        "slug": "bang-size",
        "title": "Bảng tư vấn size áo thun Lê Lan",
        "content": (
            "Bảng chọn size theo cân nặng & chiều cao tại Áo thun Lê Lan:\n"
            "- Size S: 40-48kg (cao dưới 1m58)\n"
            "- Size M: 48-56kg (cao 1m55-1m65)\n"
            "- Size L: 56-65kg (cao 1m60-1m72)\n"
            "- Size XL: 65-75kg (cao 1m65-1m78)\n"
            "- Size 2XL: 75-92kg (bigsize thoải mái)\n"
            "Lưu ý: Nếu thích mặc rộng giấu bụng hoặc bụng tròn, nên tăng lên 1 size."
        ),
    },
    {
        "slug": "phi-ship",
        "title": "Chính sách giao hàng & phí ship",
        "content": (
            "Phí ship đồng giá toàn quốc 25.000đ. "
            "Mua từ 3 áo trở lên hoặc đơn từ 350.000đ được MIỄN PHÍ SHIP (Freeship). "
            "Nội thành giao 1-2 ngày, liên tỉnh giao 2-4 ngày. Khách được kiểm tra hàng trước khi thanh toán."
        ),
    },
    {
        "slug": "doi-tra",
        "title": "Chính sách kiểm hàng & đổi size",
        "content": (
            "Shop hỗ trợ đổi size trong vòng 7 ngày kể từ khi nhận hàng (áo còn nguyên tem mác, chưa giặt). "
            "Nếu sản phẩm bị lỗi đường may hoặc giao sai mẫu/màu, shop chịu 100% phí ship đổi mới."
        ),
    },
    {
        "slug": "thanh-toan",
        "title": "Thanh toán & giữ đơn livestream",
        "content": (
            "Shop nhận thanh toán COD (nhận hàng trả tiền) hoặc chuyển khoản ngân hàng. "
            "Đơn chốt trên livestream được giữ kho tạm trong 15 phút để khách bổ sung SĐT và địa chỉ qua Messenger/Zalo. "
            "Hỗ trợ dồn đơn trong cùng ngày để tiết kiệm phí ship."
        ),
    },
]


async def seed_initial_data(session: AsyncSession) -> None:
    """Populate initial T-shirt products and shop policies if DB is empty."""
    existing_product = (await session.execute(select(Product).limit(1))).scalar_one_or_none()
    if existing_product is None:
        for item in SAMPLE_PRODUCTS:
            product = Product(
                code=item["code"],
                name=item["name"],
                description=item["description"],
                fabric=item["fabric"],
                price_vnd=item["price_vnd"],
            )
            session.add(product)
            await session.flush()
            for color, size, stock_qty in item["variants"]:
                session.add(
                    ProductVariant(
                        product_id=product.id,
                        color=color,
                        size=size,
                        stock_qty=stock_qty,
                        reserved_qty=0,
                    )
                )

    existing_policy = (await session.execute(select(ShopPolicy).limit(1))).scalar_one_or_none()
    if existing_policy is None:
        for p in SAMPLE_POLICIES:
            session.add(ShopPolicy(slug=p["slug"], title=p["title"], content=p["content"]))

    await session.commit()
