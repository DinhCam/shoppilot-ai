# ShopPilot AI — Omnichannel AI Commerce Copilot (FB Live · FB Messenger · Zalo · Excel)

[![CI](https://github.com/DinhCam/shoppilot-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/DinhCam/shoppilot-ai/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-Render-0F766E?logo=render)](https://shoppilot-ai-r8ij.onrender.com)
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/DinhCam/shoppilot-ai)

**Live Demo:** https://shoppilot-ai-r8ij.onrender.com *(Free tier may take ~30s to wake on cold start)*

Production-grade AI Engineer portfolio project built for a real Vietnamese online apparel business (**Áo thun Lê Lan**). It automates Facebook Fanpage livestream order extraction, 24/7 Facebook Messenger inbox assistance, and 1-click personal Zalo copilot workflows—while syncing seamlessly with Excel.

## Architecture

```mermaid
flowchart LR
    FBL[FB Fanpage Live Comments] --> A1[FacebookLiveAdapter]
    FBM[FB Messenger Inbox] --> A2[FacebookMessengerAdapter]
    ZLO[Zalo Personal 1-Click] --> A3[ZaloCopilotAdapter]

    A1 --> UM[UnifiedMessage + Async Queue]
    A2 --> UM
    A3 --> UM

    UM --> ML["Tier 1: Local ML Filter (scikit-learn, $0)"]
    ML -->|Noise skipped| TR[AI Traces & Metrics]
    ML -->|Business intent| GR["Guardrails (PII Mask, Injection, Human Takeover)"]
    GR --> SC["Tier 2: Semantic Cache"]
    SC -->|Miss| AI["Gemini API (google-genai Interactions API)"]
    AI --> RAG["Hybrid RAG (BM25 + gemini-embedding-2 + RRF)"]
    AI --> SQL["Transactional Inventory & Orders (SQLite / PostgreSQL)"]
    AI --> TR
```

## Key AI Engineering Highlights

- **Hexagonal Omnichannel Architecture:** Normalizes **Facebook Live**, **Facebook Messenger**, and **Zalo Copilot** into one `UnifiedMessage` pipeline.
- **Cost-Optimized Multi-Tier Routing:**
  - **Tier 1 (`scikit-learn` TF-IDF + LogisticRegression):** Filters engagement noise (*"đẹp quá"*, *"tim"*) on CPU at **\$0 LLM cost**.
  - **Tier 2 (Semantic Cache):** Instant zero-token answers for repeated FAQs.
  - **Tier 3 (`gemini-3.5-flash-lite` + Pydantic Structured Output):** High-throughput Vietnamese teencode order extraction.
  - **Tier 4 (`gemini-helium` + `gemini-embedding-2`):** Multimodal vision (product screenshot-to-SKU + Vietnamese bank transfer receipt verification) and multi-turn Messenger context (`previous_interaction_id`).
  - **Optional Calibrated Routing (`gemini-decision-2`):** Pluggable via `USE_DECISION_API=true`.
- **Hybrid RAG (BM25 + Vector + RRF):** Combines exact SKU lexical matching (`AT05`) with semantic/multimodal vector search (`gemini-embedding-2`).
- **Transactional Inventory Safety:** Atomic stock reservation (`reserved_qty`) prevents overselling during livestream peaks; supports order merging, confirm, paid, and cancel flows.
- **Production Messenger Safety:** HMAC `X-Hub-Signature-256` verification, `mid` idempotency deduplication, Meta 24-hour window guard, **Private Replies** for live comments missing phone numbers, and **Human Takeover (`is_echo`)** auto-pause.
- **Excel-First Shop Owner UX:** Upload `.xlsx` inventory sheets and export daily shipping-ready orders in 1 click.

## Quick Start (Zero Complex Setup — 3 Commands)

Requires Python 3.11+. Runs locally on SQLite out-of-the-box (works in **Demo Fallback Mode** even before adding a Gemini API key!).

```bash
# 1. Create virtualenv & install
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 2. Copy environment config (optional: add free GEMINI_API_KEY from Google AI Studio)
cp .env.example .env

# 3. Run web app & open http://127.0.0.1:8000
uvicorn app.main:app --reload
```

To switch to **Supabase / PostgreSQL + `pgvector`** later, simply update `DATABASE_URL` in `.env` (or run `docker compose up --build`).

## Tests & Evaluation Benchmark

| Metric (`evals/dataset_anonymized.jsonl`, 22 VN cases) | Score |
| :--- | :---: |
| **Intent Classification Accuracy** | **100.0%** |
| **Tier 1 ML Noise Filter Recall (\$0 LLM cost)** | **100.0%** |
| **Order Extraction & Stock Reservation Success** | **100.0%** |
| **Guardrail Escalation Recall (Complaints & Prompt Injection)** | **100.0%** |
| **Offline Eval Latency (P50 / P95)** | **2ms / 5ms** |

```bash
# Lint & Unit/Integration Tests (15 tests, mocked LLM -> $0 CI)
ruff check app tests evals scripts
pytest -v

# Run automated Evaluation Benchmark
python -m evals.run_eval
```

## Engineering Decisions & Trade-offs

1. **SQLite default → PostgreSQL/Supabase ready:** Zero local installation friction for solo development while preserving full SQLAlchemy async portability.
2. **In-process `asyncio.Queue` instead of Redis/Celery:** Keeps deployment single-service and free-tier friendly for 1 storefront; wrapped behind `AsyncEventQueue` for drop-in Redis replacement at scale.
3. **Personal Zalo 1-Click Copilot instead of unofficial bots:** Protects the shop owner's personal Zalo account from bans while still giving 1-click AI inventory lookup, vision bill check, and copy-paste replies.
4. **Native `google-genai` SDK over heavy frameworks:** Transparent control over structured outputs, latency, token costs, and error handling.
