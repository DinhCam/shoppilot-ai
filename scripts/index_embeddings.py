"""Index all products and shop policies using gemini-embedding-2 for Hybrid RAG."""

from __future__ import annotations

import asyncio
import json

from sqlalchemy import select

from app.ai.gemini_client import gemini_service
from app.db.models import Product, ShopPolicy
from app.db.seed import seed_initial_data
from app.db.session import AsyncSessionLocal, init_db


async def index_all() -> None:
    await init_db()
    async with AsyncSessionLocal() as session:
        await seed_initial_data(session)

        products = (await session.execute(select(Product))).scalars().all()
        p_count = 0
        for p in products:
            doc = f"title: {p.code} {p.name} | text: {p.description} Chất vải: {p.fabric}. Giá: {p.price_vnd}đ."
            vec = await gemini_service.embed_text(doc, task="search result")
            if vec:
                p.embedding_json = json.dumps(vec)
                p_count += 1

        policies = (await session.execute(select(ShopPolicy))).scalars().all()
        pol_count = 0
        for pol in policies:
            doc = f"title: {pol.title} | text: {pol.content}"
            vec = await gemini_service.embed_text(doc, task="search result")
            if vec:
                pol.embedding_json = json.dumps(vec)
                pol_count += 1

        await session.commit()
        print(f"Indexed {p_count}/{len(products)} products and {pol_count}/{len(policies)} policies with gemini-embedding-2.")


if __name__ == "__main__":
    asyncio.run(index_all())
