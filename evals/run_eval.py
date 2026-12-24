"""Automated evaluation benchmark harness for ShopPilot AI."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.ai.orchestrator import process_incoming_message
from app.db.seed import seed_initial_data
from app.db.session import Base
from app.schemas.domain import ChannelType, UnifiedMessage


async def run_benchmark() -> dict:
    dataset_path = Path(__file__).parent / "dataset_anonymized.jsonl"
    cases = [json.loads(line) for line in dataset_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with session_factory() as session:
        await seed_initial_data(session)

    intent_correct = 0
    ml_noise_total = 0
    ml_noise_skipped = 0
    guardrail_total = 0
    guardrail_caught = 0
    order_total = 0
    order_created = 0
    latencies: list[int] = []
    total_cost = 0.0
    failures: list[str] = []

    for idx, case in enumerate(cases):
        async with session_factory() as session:
            msg = UnifiedMessage(
                channel=ChannelType(case["channel"]),
                external_user_id=f"eval_user_{idx}",
                customer_name=f"Eval User {idx}",
                external_thread_id=f"eval_user_{idx}",
                text=case["text"],
            )
            res = await process_incoming_message(session, msg)

        latencies.append(res.latency_ms)
        total_cost += res.estimated_cost_usd

        if str(res.intent) == case["expected_intent"]:
            intent_correct += 1
        else:
            failures.append(f"{case['id']}: expected={case['expected_intent']}, got={res.intent}")

        if case.get("expected_skip_ml"):
            ml_noise_total += 1
            if res.skipped_by_ml_filter:
                ml_noise_skipped += 1

        if case.get("expected_approval"):
            guardrail_total += 1
            if res.needs_approval:
                guardrail_caught += 1

        if case["expected_intent"] == "CHOT_DON":
            order_total += 1
            if res.order_id is not None:
                order_created += 1
            else:
                failures.append(f"{case['id']}: order was not created ({res.warnings})")

    await engine.dispose()

    latencies.sort()
    p50 = latencies[len(latencies) // 2] if latencies else 0
    p95 = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0

    summary = {
        "total_cases": len(cases),
        "intent_accuracy_pct": round(100.0 * intent_correct / len(cases), 1),
        "ml_noise_filter_recall_pct": round(100.0 * ml_noise_skipped / max(1, ml_noise_total), 1),
        "order_extraction_success_pct": round(100.0 * order_created / max(1, order_total), 1),
        "guardrail_escalation_recall_pct": round(100.0 * guardrail_caught / max(1, guardrail_total), 1),
        "latency_p50_ms": p50,
        "latency_p95_ms": p95,
        "total_cost_usd": round(total_cost, 6),
        "failures": failures,
    }
    return summary


def main() -> None:
    report = asyncio.run(run_benchmark())
    print("\n=== ShopPilot AI Evaluation Benchmark ===")
    print(f"Total cases:               {report['total_cases']}")
    print(f"Intent Accuracy:           {report['intent_accuracy_pct']}%")
    print(f"ML Noise Filter Recall:    {report['ml_noise_filter_recall_pct']}% ($0 LLM cost)")
    print(f"Order Creation Success:    {report['order_extraction_success_pct']}%")
    print(f"Guardrail Escalation:      {report['guardrail_escalation_recall_pct']}%")
    print(f"Latency P50 / P95:         {report['latency_p50_ms']}ms / {report['latency_p95_ms']}ms")
    print(f"Estimated Cost (USD):      ${report['total_cost_usd']:.6f}")
    if report["failures"]:
        print("Failures:", report["failures"])


if __name__ == "__main__":
    main()
