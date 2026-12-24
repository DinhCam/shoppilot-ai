"""Hybrid RAG retrieval: BM25-style keyword matching + Vector cosine similarity + RRF fusion."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Product, ShopPolicy


def normalize_vi(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9\s]", " ", s)


def tokenize(text: str) -> list[str]:
    return [tok for tok in normalize_vi(text).split() if tok]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    a = np.asarray(vec_a, dtype=np.float32)
    b = np.asarray(vec_b, dtype=np.float32)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0.0:
        return 0.0
    return float(np.dot(a, b) / denom)


def _bm25_scores(query_tokens: list[str], docs_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75) -> list[float]:
    n_docs = len(docs_tokens)
    if n_docs == 0 or not query_tokens:
        return [0.0] * n_docs
    avgdl = sum(len(d) for d in docs_tokens) / max(1, n_docs)
    df: dict[str, int] = {}
    for d in docs_tokens:
        for t in set(d):
            df[t] = df.get(t, 0) + 1

    scores: list[float] = []
    for doc in docs_tokens:
        dl = len(doc)
        tf: dict[str, int] = {}
        for t in doc:
            tf[t] = tf.get(t, 0) + 1
        score = 0.0
        for q in query_tokens:
            if q not in tf:
                continue
            idf = math.log(1.0 + (n_docs - df.get(q, 0) + 0.5) / (df.get(q, 0) + 0.5))
            freq = tf[q]
            score += idf * (freq * (k1 + 1.0)) / (freq + k1 * (1.0 - b + b * dl / max(1.0, avgdl)))
        scores.append(score)
    return scores


@dataclass
class RetrievalHit:
    kind: str  # product | policy
    ref_id: str  # product code or policy slug
    title: str
    content: str
    score: float


async def hybrid_search(
    session: AsyncSession,
    query: str,
    query_embedding: list[float] | None = None,
    top_k: int = 4,
    rrf_k: int = 60,
) -> list[RetrievalHit]:
    """Run BM25 + Vector similarity and merge rankings with Reciprocal Rank Fusion (RRF)."""
    products = (await session.execute(select(Product))).scalars().all()
    policies = (await session.execute(select(ShopPolicy))).scalars().all()

    corpus: list[tuple[str, str, str, str, list[float] | None]] = []
    for p in products:
        variant_txt = ", ".join(
            f"{v.color} size {v.size} (còn {v.available_qty})" for v in p.variants
        )
        full_text = (
            f"Mã {p.code} | {p.name} | Giá: {p.price_vnd:,}đ | Chất vải: {p.fabric} | "
            f"Mô tả: {p.description} | Tồn kho: {variant_txt}"
        )
        emb = json.loads(p.embedding_json) if p.embedding_json else None
        corpus.append(("product", p.code, f"{p.code} - {p.name}", full_text, emb))

    for pol in policies:
        full_text = f"[{pol.title}] {pol.content}"
        emb = json.loads(pol.embedding_json) if pol.embedding_json else None
        corpus.append(("policy", pol.slug, pol.title, full_text, emb))

    if not corpus:
        return []

    # 1. BM25 lexical ranking (excels at exact SKUs like AT05, cotton, freeship)
    q_tokens = tokenize(query)
    docs_tokens = [tokenize(item[3]) for item in corpus]
    bm25_raw = _bm25_scores(q_tokens, docs_tokens)

    # Boost exact SKU match strongly
    norm_q = normalize_vi(query)
    for idx, item in enumerate(corpus):
        if item[0] == "product" and normalize_vi(item[1]) in norm_q:
            bm25_raw[idx] += 8.0

    bm25_rank = sorted(range(len(corpus)), key=lambda i: bm25_raw[i], reverse=True)
    bm25_pos = {idx: rank + 1 for rank, idx in enumerate(bm25_rank) if bm25_raw[idx] > 0}

    # 2. Vector ranking (excels at semantic & multimodal image-to-SKU search)
    vec_pos: dict[int, int] = {}
    if query_embedding:
        vec_scores = [
            cosine_similarity(query_embedding, item[4]) if item[4] else 0.0
            for item in corpus
        ]
        vec_rank = sorted(range(len(corpus)), key=lambda i: vec_scores[i], reverse=True)
        vec_pos = {idx: rank + 1 for rank, idx in enumerate(vec_rank) if vec_scores[idx] > 0.2}

    # 3. Reciprocal Rank Fusion (RRF)
    fused: list[RetrievalHit] = []
    for idx, (kind, ref_id, title, content, _) in enumerate(corpus):
        score = 0.0
        if idx in bm25_pos:
            score += 1.0 / (rrf_k + bm25_pos[idx])
        if idx in vec_pos:
            score += 1.2 / (rrf_k + vec_pos[idx])
        if score > 0:
            fused.append(RetrievalHit(kind=kind, ref_id=ref_id, title=title, content=content, score=score))

    fused.sort(key=lambda h: h.score, reverse=True)
    return fused[:top_k]
