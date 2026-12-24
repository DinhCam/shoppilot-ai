"""Semantic Cache backed by SQLite/PostgreSQL to answer frequent FAQs at zero LLM cost."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.retrieval import cosine_similarity, normalize_vi
from app.core.config import get_settings
from app.db.models import SemanticCacheEntry


async def lookup_semantic_cache(
    session: AsyncSession,
    query: str,
    query_embedding: list[float] | None = None,
) -> str | None:
    """Return cached reply if normalized text matches or cosine similarity >= threshold."""
    entries = (await session.execute(select(SemanticCacheEntry))).scalars().all()
    if not entries:
        return None

    norm_q = normalize_vi(query)
    threshold = get_settings().semantic_cache_threshold
    best_entry: SemanticCacheEntry | None = None
    best_score = 0.0

    for entry in entries:
        if normalize_vi(entry.query_text) == norm_q:
            best_entry = entry
            best_score = 1.0
            break
        if query_embedding and entry.embedding_json:
            emb = json.loads(entry.embedding_json)
            sim = cosine_similarity(query_embedding, emb)
            if sim >= threshold and sim > best_score:
                best_score = sim
                best_entry = entry

    if best_entry is not None:
        best_entry.hits += 1
        await session.commit()
        return best_entry.reply_text
    return None


async def store_semantic_cache(
    session: AsyncSession,
    query: str,
    reply: str,
    embedding: list[float] | None,
) -> None:
    """Store a general FAQ answer in semantic cache."""
    if not query.strip() or not reply.strip():
        return
    entry = SemanticCacheEntry(
        query_text=query.strip(),
        reply_text=reply.strip(),
        embedding_json=json.dumps(embedding or []),
        hits=0,
    )
    session.add(entry)
    await session.commit()
