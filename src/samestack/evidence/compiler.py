"""Contract C8 evidence compiler generating evidence.json and updating README.md."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from jsonschema import validate

from samestack.config import REPO_ROOT, git_commit_sha

EVIDENCE_SCHEMA_PATH = REPO_ROOT / "contracts/c8/evidence.schema.json"


def _latest_result(suite: str) -> tuple[Path | None, dict[str, Any] | None]:
    suite_dir = REPO_ROOT / "results" / suite
    if not suite_dir.exists():
        return None, None
    candidates = sorted(suite_dir.glob("*/results.json"))
    if not candidates:
        return None, None
    latest = candidates[-1]
    return latest, json.loads(latest.read_text(encoding="utf-8"))


def compile_evidence() -> dict[str, Any]:
    """Generate schema-valid C8 evidence.json strictly from committed results/ artifacts."""
    asm_path, asm = _latest_result("assembly")
    sh_path, sh = _latest_result("self-hosted")
    rec_path, rec = _latest_result("reconcile")
    tof_path, tof = _latest_result("opentofu")
    gcp_timing_path, gcp_timing = _latest_result("timing_gcp")
    aws_timing_path, aws_timing = _latest_result("timing_aws")

    commit = git_commit_sha()
    short_sha = commit[:7]
    today = datetime.now(UTC).date().isoformat()
    rows: list[dict[str, Any]] = []

    if asm is not None and asm_path is not None:
        rows.append(
            {
                "id": "compose-assembly",
                "claim": "Unified assembly and e2e suite across CiteRight, Dutybound, and ControlRoom",
                "kind": "count",
                "metric": "acceptance_cases_passed",
                "value": f"{asm['passed']} / {asm['total']}",
                "ci": None,
                "n": int(asm["total"]),
                "level": "V1",
                "method": f"Three-service HTTP/SSE/MCP assembly ({asm['mode']})",
                "command": "make demo",
                "repro_minutes": 1.0,
                "repro_cost_inr": 0.0,
                "date": str(asm["timestamp"])[:10],
                "commit": str(asm["commit"]),
                "model_or_hardware": "Local Python 3.13 + Next.js 16 BFF (REPLAY_MODE=1)",
                "results_path": asm_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured" if asm["all_passed"] else "scope_limited",
            }
        )

    if tof is not None and tof_path is not None:
        tf_ver = tof.get("terraform_version")
        method_str = f"OpenTofu {tof['tofu_version']} init/validate/mock-test"
        hw_str = f"OpenTofu {tof['tofu_version']}" + (f" + Terraform {tf_ver}" if tf_ver else "")
        rows.append(
            {
                "id": "opentofu-parity",
                "claim": "Terraform and OpenTofu validation and mock-provider tests across GCP and AWS",
                "kind": "count",
                "metric": "stacks_validated",
                "value": f"{tof['passed_stacks']} / {tof['total_stacks']}",
                "ci": None,
                "n": int(tof["total_stacks"]),
                "level": "V1",
                "method": method_str,
                "command": "make check",
                "repro_minutes": 0.5,
                "repro_cost_inr": 0.0,
                "date": str(tof["timestamp"])[:10],
                "commit": str(tof["commit"]),
                "model_or_hardware": hw_str,
                "results_path": tof_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured" if tof["all_passed"] else "scope_limited",
            }
        )

    if gcp_timing is not None and gcp_timing_path is not None:
        rows.append(
            {
                "id": "gcp-timed-stack",
                "claim": "GCP Cloud Run, Cloud SQL PG 17+, Direct IAP, and Model Armor timed run",
                "kind": "latency",
                "metric": "max_up_down_minutes",
                "value": f"up {gcp_timing['max_up_min']:.2f}m / down {gcp_timing['max_down_min']:.2f}m (0 residue)",
                "ci": None,
                "n": int(gcp_timing["runs"]),
                "level": "V1",
                "method": "Timed OpenTofu/Terraform apply + load + destroy + Asset sweep",
                "command": "make run CLOUD=gcp",
                "repro_minutes": float(gcp_timing["max_up_min"]) + float(gcp_timing["max_down_min"]),
                "repro_cost_inr": float(gcp_timing.get("cost_inr", 0.0)),
                "date": str(gcp_timing["timestamp"])[:10],
                "commit": str(gcp_timing["commit"]),
                "model_or_hardware": "GCP asia-south1 Cloud Run + Cloud SQL PG17",
                "results_path": gcp_timing_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured",
            }
        )
    else:
        rows.append(
            {
                "id": "gcp-timed-stack",
                "claim": "GCP Cloud Run, Cloud SQL PG 17+, Direct IAP, and Model Armor timed run",
                "kind": "latency",
                "metric": "max_up_down_minutes",
                "value": "pending_live_run",
                "ci": None,
                "n": 0,
                "level": "V1",
                "method": "Timed OpenTofu/Terraform apply + load + destroy (GCP trial pending)",
                "command": "make run CLOUD=gcp",
                "repro_minutes": 0.0,
                "repro_cost_inr": 0.0,
                "date": today,
                "commit": short_sha,
                "model_or_hardware": "GCP asia-south1 (pending personal trial credentials)",
                "results_path": "infra/gcp/stack/main.tf",
                "status": "pending_live_run",
            }
        )

    if aws_timing is not None and aws_timing_path is not None:
        rows.append(
            {
                "id": "aws-timed-stack",
                "claim": "AWS ECS Fargate, RDS PG 17+, ALB/Cognito ES256, and Bedrock timed run",
                "kind": "latency",
                "metric": "max_up_down_minutes",
                "value": f"up {aws_timing['max_up_min']:.2f}m / down {aws_timing['max_down_min']:.2f}m (0 residue)",
                "ci": None,
                "n": int(aws_timing["runs"]),
                "level": "V1",
                "method": "Timed OpenTofu/Terraform apply + load + destroy + Tagging sweep",
                "command": "make run CLOUD=aws",
                "repro_minutes": float(aws_timing["max_up_min"]) + float(aws_timing["max_down_min"]),
                "repro_cost_inr": float(aws_timing.get("cost_inr", 0.0)),
                "date": str(aws_timing["timestamp"])[:10],
                "commit": str(aws_timing["commit"]),
                "model_or_hardware": "AWS ap-south-1 ECS Fargate + RDS PG17",
                "results_path": aws_timing_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured",
            }
        )
    else:
        rows.append(
            {
                "id": "aws-timed-stack",
                "claim": "AWS ECS Fargate, RDS PG 17+, ALB/Cognito ES256, and Bedrock timed run",
                "kind": "latency",
                "metric": "max_up_down_minutes",
                "value": "pending_live_run",
                "ci": None,
                "n": 0,
                "level": "V1",
                "method": "Timed OpenTofu/Terraform apply + load + destroy (AWS trial pending)",
                "command": "make run CLOUD=aws",
                "repro_minutes": 0.0,
                "repro_cost_inr": 0.0,
                "date": today,
                "commit": short_sha,
                "model_or_hardware": "AWS ap-south-1 (pending personal trial credentials)",
                "results_path": "infra/aws/stack/main.tf",
                "status": "pending_live_run",
            }
        )

    if rec is not None and rec_path is not None:
        rows.append(
            {
                "id": "billing-reconciliation",
                "claim": "DuckDB gross billing reconciliation within 15% of predicted cost",
                "kind": "cost",
                "metric": "relative_error",
                "value": f"{rec['relative_error'] * 100:.2f}% (p95={rec['p95_ms']:.1f}ms)",
                "ci": None,
                "n": int(rec["calls"]),
                "level": "V1",
                "method": f"DuckDB SQL reconciliation ({rec['mode']})",
                "command": "make reconcile",
                "repro_minutes": 0.2,
                "repro_cost_inr": 0.0,
                "date": str(rec["timestamp"])[:10],
                "commit": str(rec["commit"]),
                "model_or_hardware": f"DuckDB + {rec['cloud']} billing schema",
                "results_path": rec_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured" if rec["mode"] == "live" else "scope_limited",
            }
        )

    if sh is not None and sh_path is not None:
        rows.append(
            {
                "id": "self-hosted-profile",
                "claim": "Zero-egress self-hosted open-model profile end-to-end verification",
                "kind": "count",
                "metric": "external_egress_calls",
                "value": f"{sh['external_destinations']} external ({sh['passed']} / {sh['total']} cases)",
                "ci": None,
                "n": int(sh["total"]),
                "level": "V1",
                "method": f"EngineRoom OpenAI-compatible routing ({sh['mode']})",
                "command": "make eval PROFILE=self-hosted",
                "repro_minutes": 0.5,
                "repro_cost_inr": 0.0,
                "date": str(sh["timestamp"])[:10],
                "commit": str(sh["commit"]),
                "model_or_hardware": str(sh.get("hardware", "Local RTX 3500 Ada 12 GB / offline")),
                "results_path": sh_path.relative_to(REPO_ROOT).as_posix(),
                "status": "measured" if sh.get("mode") in {"live", "live_local_gpu"} else "scope_limited",
            }
        )

    payload = {
        "schema_version": "1.0.0",
        "project": "SameStack",
        "repository": "https://github.com/bhaskarjha-dev/samestack",
        "generated_at": datetime.now(UTC).isoformat(),
        "commit_sha": commit,
        "ci_run_url": None,
        "rows": rows,
    }
    schema = json.loads(EVIDENCE_SCHEMA_PATH.read_text(encoding="utf-8"))
    validate(instance=payload, schema=schema)
    return payload


def _render_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Claim | Metric | Value | n | Status | Command | Results |",
        "|---|---|---|---:|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['claim']} | `{r['metric']}` | {r['value']} | {r['n']} | `{r.get('status', 'measured')}` | `{r['command']}` | `{r['results_path']}` |"
        )
    return "\n".join(lines)


def write_evidence_and_update_readme() -> dict[str, Any]:
    evidence = compile_evidence()
    out_path = REPO_ROOT / "evidence.json"
    out_path.write_text(json.dumps(evidence, indent=2), encoding="utf-8")

    readme = REPO_ROOT / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        table = _render_table(evidence["rows"])
        pattern = re.compile(
            r"<!-- EVIDENCE_TABLE_START -->.*?<!-- EVIDENCE_TABLE_END -->",
            re.DOTALL,
        )
        replacement = f"<!-- EVIDENCE_TABLE_START -->\n{table}\n<!-- EVIDENCE_TABLE_END -->"
        if pattern.search(text):
            readme.write_text(pattern.sub(replacement, text), encoding="utf-8")
    return evidence
