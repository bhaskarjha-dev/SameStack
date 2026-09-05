"""Ex-ante cost forecasting and DuckDB gross pre-credit billing reconciliation (AC5)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import yaml

from samestack.config import REPO_ROOT, git_commit_sha, load_price_table

PRICES_DIR = REPO_ROOT / "cost/prices"
QUERIES_DIR = REPO_ROOT / "cost/queries"


@dataclass(frozen=True, slots=True)
class ForecastReport:
    cloud: str
    profile: str
    duration_minutes: float
    estimated_requests: int
    infra_usd: float
    model_usd: float
    total_usd: float
    total_inr: float
    within_budget_cap: bool
    cap_usd: float = 5.00

    def to_dict(self) -> dict[str, Any]:
        return {
            "cloud": self.cloud,
            "profile": self.profile,
            "duration_minutes": self.duration_minutes,
            "estimated_requests": self.estimated_requests,
            "infra_usd": self.infra_usd,
            "model_usd": self.model_usd,
            "total_usd": self.total_usd,
            "total_inr": self.total_inr,
            "within_budget_cap": self.within_budget_cap,
            "cap_usd": self.cap_usd,
        }


def forecast_run(
    *,
    cloud: str,
    profile: str = "standard",
    duration_minutes: float = 30.0,
    estimated_requests: int = 3600,
    cap_usd: float = 5.00,
) -> ForecastReport:
    """Compute ex-ante gross list-price cost estimate for one timed run."""
    prices = load_price_table()
    if profile == "self-hosted":
        model_id = "Qwen/Qwen3-4B-Instruct"
        usd_per_req, _ = prices.compute_cost(model_id, 600, 150, 120)
        return ForecastReport(
            cloud="self-hosted",
            profile=profile,
            duration_minutes=duration_minutes,
            estimated_requests=estimated_requests,
            infra_usd=0.0,
            model_usd=round(usd_per_req * estimated_requests, 6),
            total_usd=round(usd_per_req * estimated_requests, 6),
            total_inr=round(usd_per_req * estimated_requests * prices.usd_to_inr, 4),
            within_budget_cap=True,
            cap_usd=cap_usd,
        )

    rate_doc = yaml.safe_load((PRICES_DIR / f"{cloud}.yaml").read_text(encoding="utf-8"))
    rates = rate_doc["rates"]
    hours = duration_minutes / 60.0
    seconds = duration_minutes * 60.0

    if cloud == "gcp":
        # 4 Cloud Run containers active ~15% duty cycle across 30 min + Cloud SQL PG17 + KMS + Secrets
        active_sec = seconds * 0.25
        infra_usd = (
            (active_sec * 2.0 * rates["cloud_run_vcpu_second_usd"])
            + (active_sec * 2.0 * rates["cloud_run_gib_second_usd"])
            + ((estimated_requests / 1_000_000.0) * rates["cloud_run_request_per_1m_usd"])
            + (hours * rates["cloud_sql_db_f1_micro_hour_usd"])
            + (rates["cloud_kms_key_version_month_usd"] / 720.0 * hours)
            + (2 * rates["secret_manager_version_month_usd"] / 720.0 * hours)
        )
        model_id = "gemini-3.5-flash-lite"
    else:
        # 4 Fargate tasks (~1.5 vCPU, 3 GiB combined) + ALB + RDS db.t4g.micro + KMS + Secrets
        infra_usd = (
            (hours * 1.5 * rates["fargate_vcpu_hour_usd"])
            + (hours * 3.0 * rates["fargate_gib_hour_usd"])
            + (hours * (rates["alb_hour_usd"] + rates["alb_lcu_hour_usd"]))
            + (hours * rates["rds_db_t4g_micro_hour_usd"])
            + (rates["kms_key_month_usd"] / 720.0 * hours)
            + (rates["secrets_manager_secret_month_usd"] / 720.0 * hours)
        )
        model_id = "anthropic.claude-3-5-haiku-20241022-v1:0"

    per_req_usd, _ = prices.compute_cost(model_id, 550, 150, 110)
    # 50% exact-match cache hit ratio for repeated burst traffic
    model_usd = per_req_usd * estimated_requests * 0.5
    total_usd = round(infra_usd + model_usd, 6)
    total_inr = round(total_usd * prices.usd_to_inr, 4)

    return ForecastReport(
        cloud=cloud,
        profile=profile,
        duration_minutes=duration_minutes,
        estimated_requests=estimated_requests,
        infra_usd=round(infra_usd, 6),
        model_usd=round(model_usd, 6),
        total_usd=total_usd,
        total_inr=total_inr,
        within_budget_cap=total_usd <= cap_usd,
        cap_usd=cap_usd,
    )


def summarize_usage_jsonl(usage_jsonl_path: Path, load_run: str | None = None) -> dict[str, Any]:
    """Aggregate per-call model cost and latency telemetry from load-driver JSONL logs."""
    model_usd = 0.0
    model_inr = 0.0
    calls = 0
    latencies: list[float] = []
    for line in usage_jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if load_run and item.get("load_run") != load_run:
            continue
        calls += 1
        model_usd += float(item.get("cost_usd", 0.0))
        model_inr += float(item.get("cost_inr", 0.0))
        latencies.append(float(item.get("latency_ms", 0.0)))
    latencies.sort()
    p50 = latencies[len(latencies) // 2] if latencies else 0.0
    p95_idx = min(len(latencies) - 1, int(len(latencies) * 0.95)) if latencies else 0
    p95 = latencies[p95_idx] if latencies else 0.0
    return {
        "calls": calls,
        "model_usd": round(model_usd, 6),
        "model_inr": round(model_inr, 4),
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
    }


def reconcile_billing(
    *,
    cloud: str,
    load_run: str,
    billing_csv_path: Path,
    usage_jsonl_path: Path,
    destroy_utc: str,
    duration_minutes: float,
    output_dir: Path | None = None,
    mode: str = "live",
) -> dict[str, Any]:
    """Reconcile predicted gross cost against sanitized BigQuery or AWS CUR 2.0 exports in DuckDB."""
    forecast = forecast_run(cloud=cloud, duration_minutes=duration_minutes, estimated_requests=0)
    usage_stats = summarize_usage_jsonl(usage_jsonl_path, load_run=load_run)
    predicted_gross_usd = round(forecast.infra_usd + usage_stats["model_usd"], 6)

    con = duckdb.connect(database=":memory:")
    table_name = "bq_export" if cloud == "gcp" else "aws_cur_export"
    con.execute(
        f"CREATE TABLE {table_name} AS SELECT * FROM read_csv_auto(?)",
        [billing_csv_path.as_posix()],
    )
    sql = (QUERIES_DIR / f"reconcile_{cloud}.sql").read_text(encoding="utf-8")
    row = con.execute(sql, [destroy_utc, load_run]).fetchone()
    con.close()

    if row is None:
        raise ValueError(f"No billing export rows found for load_run={load_run} in {billing_csv_path}")

    line_count = int(row[1])
    billed_gross_usd = float(row[2])
    post_destroy_usd = float(row[3])
    rel_error = (
        abs(predicted_gross_usd - billed_gross_usd) / billed_gross_usd
        if billed_gross_usd > 0
        else (0.0 if predicted_gross_usd == 0.0 else 1.0)
    )

    prices = load_price_table()
    result = {
        "schema_version": "1.0.0",
        "cloud": cloud,
        "load_run": load_run,
        "mode": mode,
        "timestamp": datetime.now(UTC).isoformat(),
        "commit": git_commit_sha()[:7],
        "duration_minutes": round(duration_minutes, 3),
        "line_count": line_count,
        "predicted_infra_usd": forecast.infra_usd,
        "predicted_model_usd": usage_stats["model_usd"],
        "predicted_gross_usd": predicted_gross_usd,
        "billed_gross_usd": round(billed_gross_usd, 6),
        "predicted_gross_inr": round(predicted_gross_usd * prices.usd_to_inr, 4),
        "billed_gross_inr": round(billed_gross_usd * prices.usd_to_inr, 4),
        "relative_error": round(rel_error, 6),
        "within_15_pct": rel_error <= 0.15,
        "post_destroy_usd": round(post_destroy_usd, 6),
        "zero_post_destroy_charges": post_destroy_usd == 0.0,
        "p50_ms": usage_stats["p50_ms"],
        "p95_ms": usage_stats["p95_ms"],
        "calls": usage_stats["calls"],
    }

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
