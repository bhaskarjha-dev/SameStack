"""Async Python load driver and scripted Dutybound approver (zero Locust)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from samestack.auth import client_auth_headers_from_env
from samestack.config import git_commit_sha


@dataclass(frozen=True, slots=True)
class LoadSummary:
    load_run: str
    cloud: str
    mode: str
    total_requests: int
    succeeded: int
    failed: int
    cold_start_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float
    dutybound_approved_runs: int
    usage_jsonl_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "load_run": self.load_run,
            "cloud": self.cloud,
            "mode": self.mode,
            "timestamp": datetime.now(UTC).isoformat(),
            "commit": git_commit_sha()[:7],
            "total_requests": self.total_requests,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "cold_start_ms": self.cold_start_ms,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "max_ms": self.max_ms,
            "dutybound_approved_runs": self.dutybound_approved_runs,
            "usage_jsonl_path": self.usage_jsonl_path,
        }


async def run_async_load(
    *,
    citeright_url: str,
    dutybound_url: str,
    load_run: str,
    cloud: str = "local",
    concurrency: int = 8,
    rounds: int = 3,
    requests_per_round: int = 8,
    usage_log_path: Path,
    headers: dict[str, str] | None = None,
    citeright_app: Any | None = None,
    dutybound_app: Any | None = None,
    mode: str = "offline_asgi",
) -> LoadSummary:
    """Drive concurrent CiteRight RAG bursts and scripted Dutybound approval runs."""
    base_hdrs = {
        **client_auth_headers_from_env(),
        **(
            headers
            or {
                "x-samestack-tenant": "tenant_a",
                "x-samestack-sub": "load-driver@synthetic.local",
                "x-samestack-scopes": "citeright:read dutybound:run dutybound:approve",
            }
        ),
    }
    os.environ["LOAD_RUN_ID"] = load_run

    cr_kwargs: dict[str, Any] = {"base_url": citeright_url, "timeout": 15.0}
    if citeright_app is not None:
        cr_kwargs["transport"] = httpx.ASGITransport(app=citeright_app)

    db_kwargs: dict[str, Any] = {"base_url": dutybound_url, "timeout": 15.0}
    if dutybound_app is not None:
        db_kwargs["transport"] = httpx.ASGITransport(app=dutybound_app)

    latencies: list[float] = []
    succeeded = 0
    failed = 0
    approved_runs = 0
    usage_records: list[dict[str, Any]] = []

    async with httpx.AsyncClient(**cr_kwargs) as cr_client, httpx.AsyncClient(**db_kwargs) as db_client:
        # Measure initial request (captures cold-start latency on Cloud Run / ECS Fargate)
        t_cold0 = time.perf_counter()
        cold_resp = await cr_client.get("/readyz", headers=base_hdrs)
        cold_start_ms = round((time.perf_counter() - t_cold0) * 1000.0, 2)
        if cold_resp.status_code != 200:
            failed += 1

        sem = asyncio.Semaphore(concurrency)

        async def one_answer(idx: int) -> None:
            nonlocal succeeded, failed
            async with sem:
                t0 = time.perf_counter()
                resp = await cr_client.post(
                    "/v1/answer",
                    headers=base_hdrs,
                    json={
                        "question": f"What reporting obligation applies to NBFC-ICC entities ({idx % 3})?",
                        "applies_to": "nbfc",
                    },
                )
                dt = round((time.perf_counter() - t0) * 1000.0, 2)
                latencies.append(dt)
                if resp.status_code == 200:
                    succeeded += 1
                    data = resp.json()
                    usage = data.get("usage", {})
                    for call in usage.get("calls", []):
                        usage_records.append(
                            {
                                "timestamp": datetime.now(UTC).isoformat(),
                                "load_run": load_run,
                                "operation": call.get("operation"),
                                "alias": call.get("alias"),
                                "resolved_model": call.get("resolved_model"),
                                "input_tokens": call.get("input_tokens", 0),
                                "cached_tokens": call.get("cached_tokens", 0),
                                "output_tokens": call.get("output_tokens", 0),
                                "cost_usd": 0.0 if usage.get("cache_hit") else call.get("cost_usd", 0.0),
                                "cost_inr": 0.0 if usage.get("cache_hit") else call.get("cost_inr", 0.0),
                                "latency_ms": dt,
                                "cache_hit": bool(usage.get("cache_hit", False)),
                            }
                        )
                else:
                    failed += 1

        for r in range(rounds):
            tasks = [one_answer(r * requests_per_round + i) for i in range(requests_per_round)]
            await asyncio.gather(*tasks)

            # Scripted Dutybound run + human approval round-trip
            t_run = time.perf_counter()
            run_resp = await db_client.post(
                "/v1/runs",
                headers=base_hdrs,
                json={"circular_ref": "RBI-DOR-2026-14", "query": "RBI-DOR-2026-14 liquidity stress"},
            )
            if run_resp.status_code in {200, 201}:
                created = run_resp.json()
                dec_resp = await db_client.post(
                    f"/v1/approvals/{created['approval_id']}/decide",
                    headers=base_hdrs,
                    json={
                        "decision": "approved",
                        "action_hash": created["action_hash"],
                        "reason": "Scripted load-driver verification",
                    },
                )
                latencies.append(round((time.perf_counter() - t_run) * 1000.0, 2))
                if dec_resp.status_code == 200:
                    approved_runs += 1
                    succeeded += 1
                else:
                    failed += 1
            else:
                failed += 1

    usage_log_path.parent.mkdir(parents=True, exist_ok=True)
    with usage_log_path.open("w", encoding="utf-8") as fh:
        for rec in usage_records:
            fh.write(json.dumps(rec) + "\n")

    lat_sorted = sorted(latencies)
    p50 = lat_sorted[len(lat_sorted) // 2] if lat_sorted else 0.0
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))] if lat_sorted else 0.0
    mx = lat_sorted[-1] if lat_sorted else 0.0

    return LoadSummary(
        load_run=load_run,
        cloud=cloud,
        mode=mode,
        total_requests=succeeded + failed,
        succeeded=succeeded,
        failed=failed,
        cold_start_ms=cold_start_ms,
        p50_ms=p50,
        p95_ms=p95,
        max_ms=mx,
        dutybound_approved_runs=approved_runs,
        usage_jsonl_path=usage_log_path.as_posix(),
    )
