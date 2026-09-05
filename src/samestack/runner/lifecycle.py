"""Timed cloud stack lifecycle orchestration, migration/seed jobs, residue sweep, and TTL reaper."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from samestack.config import REPO_ROOT, git_commit_sha
from samestack.cost.reconcile import forecast_run
from samestack.runner.drift import resolve_iac_tool


def _run_cmd(args: list[str], *, cwd: Path = REPO_ROOT) -> tuple[int, str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)
    elapsed_min = round((time.perf_counter() - t0) / 60.0, 4)
    return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip(), elapsed_min


def _require_safe_gcp_account() -> str | None:
    """Require explicit personal trial project opt-in before running live GCP mutations."""
    proj = os.getenv("GCP_PROJECT_ID", "").strip()
    if os.getenv("SAMESTACK_ALLOW_LIVE_CLOUD", "0") != "1":
        raise RuntimeError(
            "Set SAMESTACK_ALLOW_LIVE_CLOUD=1 after verifying gcloud targets your personal GCP trial project."
        )
    return proj or None


def stand_up_stack(
    *,
    cloud: str,
    load_run: str,
    var_file: Path | None = None,
) -> dict[str, Any]:
    """Execute timed OpenTofu/Terraform apply under the < 30.0 min gate."""
    if cloud == "gcp":
        _require_safe_gcp_account()
    _tool_name, tool_exe = resolve_iac_tool("tofu")
    stack_dir = REPO_ROOT / f"infra/{cloud}/stack"
    start_utc = datetime.now(UTC).isoformat()

    init_rc, init_out, _ = _run_cmd([tool_exe, f"-chdir={stack_dir}", "init", "-input=false"])
    if init_rc != 0:
        raise RuntimeError(f"IaC init failed for {cloud}: {init_out[:400]}")

    apply_cmd = [
        tool_exe,
        f"-chdir={stack_dir}",
        "apply",
        "-auto-approve",
        "-input=false",
        f"-var=load_run={load_run}",
    ]
    if var_file is not None:
        apply_cmd.append(f"-var-file={var_file}")
    rc, out, mins = _run_cmd(apply_cmd)
    end_utc = datetime.now(UTC).isoformat()
    if rc != 0:
        raise RuntimeError(f"IaC apply failed for {cloud} in {mins:.2f}m: {out[:600]}")

    out_rc, raw_outputs, _ = _run_cmd([tool_exe, f"-chdir={stack_dir}", "output", "-json"])
    outputs = json.loads(raw_outputs) if out_rc == 0 and raw_outputs.strip().startswith("{") else {}
    record = {
        "cloud": cloud,
        "load_run": load_run,
        "phase": "up",
        "started_utc": start_utc,
        "finished_utc": end_utc,
        "duration_minutes": mins,
        "within_30_min": mins < 30.0,
        "commit": git_commit_sha()[:7],
        "outputs": outputs,
    }
    timing_dir = REPO_ROOT / "results/timing" / load_run
    timing_dir.mkdir(parents=True, exist_ok=True)
    (timing_dir / f"{cloud}_up.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def _output_val(outputs: dict[str, Any], key: str, default: Any = None) -> Any:
    entry = outputs.get(key)
    if isinstance(entry, dict) and "value" in entry:
        return entry["value"]
    return entry if entry is not None else default


def run_migration_and_seed_jobs(
    *,
    cloud: str,
    load_run: str,
    outputs: dict[str, Any] | None = None,
    runner: Callable[[list[str]], tuple[int, str, float]] | None = None,
) -> dict[str, Any]:
    """Execute migration then C1 seed jobs on Cloud Run Jobs (GCP) or ECS Fargate tasks (AWS)."""
    exec_fn = runner or (lambda cmd: _run_cmd(cmd))
    outs = outputs or {}

    if cloud == "gcp":
        proj = _require_safe_gcp_account() or os.getenv("GCP_PROJECT_ID", "").strip()
        if not proj:
            raise RuntimeError("GCP_PROJECT_ID required to run Cloud Run migrate/seed jobs.")
        region = os.getenv("GCP_REGION", "asia-south1")
        migrate_job = str(_output_val(outs, "migrate_job_name") or f"samestack-migrate-{load_run}")
        seed_job = str(_output_val(outs, "seed_job_name") or f"samestack-seed-{load_run}")
        for job in (migrate_job, seed_job):
            rc, out, _ = exec_fn(
                [
                    "gcloud",
                    "run",
                    "jobs",
                    "execute",
                    job,
                    f"--region={region}",
                    f"--project={proj}",
                    "--wait",
                ]
            )
            if rc != 0:
                raise RuntimeError(f"GCP job {job} failed: {out[:400]}")
        return {"cloud": "gcp", "migrated": True, "seeded": True}

    cluster = str(_output_val(outs, "ecs_cluster_name", f"samestack-ecs-{load_run}"))
    subnets = list(_output_val(outs, "private_subnet_ids") or _output_val(outs, "private_subnets") or [])
    sg = str(_output_val(outs, "ecs_security_group_id", ""))
    migrate_td = str(
        _output_val(outs, "migrate_task_definition")
        or _output_val(outs, "migrate_task_definition_arn")
        or f"samestack-migrate-{load_run}"
    )
    seed_td = str(
        _output_val(outs, "seed_task_definition")
        or _output_val(outs, "seed_task_definition_arn")
        or f"samestack-seed-{load_run}"
    )
    if not subnets or not sg:
        raise RuntimeError("AWS outputs private_subnet_ids and ecs_security_group_id required for Fargate jobs.")
    net_cfg = (
        f"awsvpcConfiguration={{subnets=[{','.join(subnets)}],securityGroups=[{sg}],assignPublicIp=DISABLED}}"
    )
    aws_region = os.getenv("AWS_REGION", "ap-south-1")

    for task_def in (migrate_td, seed_td):
        rc, out, _ = exec_fn(
            [
                "aws",
                "ecs",
                "run-task",
                "--region",
                aws_region,
                "--cluster",
                cluster,
                "--launch-type",
                "FARGATE",
                "--task-definition",
                task_def,
                "--network-configuration",
                net_cfg,
                "--output",
                "json",
            ]
        )
        if rc != 0:
            raise RuntimeError(f"ECS run-task failed for {task_def}: {out[:400]}")
        parsed = json.loads(out or "{}")
        arns = [str(t["taskArn"]) for t in parsed.get("tasks", [])]
        if not arns:
            raise RuntimeError(f"No ECS task ARN returned for {task_def}: {out[:400]}")
        wait_rc, wait_out, _ = exec_fn(
            ["aws", "ecs", "wait", "tasks-stopped", "--region", aws_region, "--cluster", cluster, "--tasks", *arns]
        )
        if wait_rc != 0:
            raise RuntimeError(f"ECS wait tasks-stopped failed for {task_def}: {wait_out[:400]}")
        desc_rc, desc_out, _ = exec_fn(
            [
                "aws",
                "ecs",
                "describe-tasks",
                "--region",
                aws_region,
                "--cluster",
                cluster,
                "--tasks",
                *arns,
                "--output",
                "json",
            ]
        )
        if desc_rc != 0:
            raise RuntimeError(f"ECS describe-tasks failed for {task_def}: {desc_out[:400]}")
        for task in json.loads(desc_out or "{}").get("tasks", []):
            for container in task.get("containers", []):
                if int(container.get("exitCode", 1)) != 0:
                    raise RuntimeError(f"ECS job container exited non-zero for {task_def}: {container}")
    return {"cloud": "aws", "migrated": True, "seeded": True}


def tear_down_stack(
    *,
    cloud: str,
    load_run: str,
    var_file: Path | None = None,
) -> dict[str, Any]:
    """Execute timed OpenTofu/Terraform destroy under the < 30.0 min gate."""
    if cloud == "gcp":
        _require_safe_gcp_account()
    _tool_name, tool_exe = resolve_iac_tool("tofu")
    stack_dir = REPO_ROOT / f"infra/{cloud}/stack"
    start_utc = datetime.now(UTC).isoformat()

    destroy_cmd = [
        tool_exe,
        f"-chdir={stack_dir}",
        "destroy",
        "-auto-approve",
        "-input=false",
        f"-var=load_run={load_run}",
    ]
    if var_file is not None:
        destroy_cmd.append(f"-var-file={var_file}")
    rc, out, mins = _run_cmd(destroy_cmd)
    end_utc = datetime.now(UTC).isoformat()
    if rc != 0:
        raise RuntimeError(f"IaC destroy failed for {cloud} in {mins:.2f}m: {out[:600]}")

    record = {
        "cloud": cloud,
        "load_run": load_run,
        "phase": "down",
        "started_utc": start_utc,
        "finished_utc": end_utc,
        "duration_minutes": mins,
        "within_30_min": mins < 30.0,
        "commit": git_commit_sha()[:7],
    }
    timing_dir = REPO_ROOT / "results/timing" / load_run
    timing_dir.mkdir(parents=True, exist_ok=True)
    (timing_dir / f"{cloud}_down.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def sweep_residue(*, cloud: str, load_run: str) -> dict[str, Any]:
    """Verify zero leftover tagged/labelled resources remain after teardown (LC3)."""
    leftovers: list[str] = []
    if cloud == "gcp":
        proj = _require_safe_gcp_account()
        if not proj:
            raise RuntimeError("GCP_PROJECT_ID required for live Cloud Asset residue sweep.")
        rc, out, _ = _run_cmd(
            [
                "gcloud",
                "asset",
                "search-all-resources",
                f"--scope=projects/{proj}",
                f"--query=labels.load_run={load_run}",
                "--format=json",
            ]
        )
        if rc != 0:
            raise RuntimeError(f"gcloud asset sweep failed: {out}")
        items = json.loads(out or "[]")
        leftovers = [str(it.get("name")) for it in items]
    else:
        import boto3

        client = boto3.client("resourcegroupstaggingapi", region_name=os.getenv("AWS_REGION", "ap-south-1"))
        resp = client.get_resources(TagFilters=[{"Key": "load_run", "Values": [load_run]}])
        leftovers = [str(r.get("ResourceARN")) for r in resp.get("ResourceTagMappingList", [])]

    return {
        "cloud": cloud,
        "load_run": load_run,
        "residue_count": len(leftovers),
        "zero_residue": len(leftovers) == 0,
        "leftover_resources": leftovers,
        "checked_utc": datetime.now(UTC).isoformat(),
    }


def reap_expired_runs(*, cloud: str, max_age_minutes: int = 45) -> dict[str, Any]:
    """Safety TTL reaper identifying tagged ephemeral runs older than max_age_minutes."""
    timing_root = REPO_ROOT / "results/timing"
    expired: list[str] = []
    now = datetime.now(UTC)
    if timing_root.exists():
        for up_file in timing_root.glob(f"*/{cloud}_up.json"):
            data = json.loads(up_file.read_text(encoding="utf-8"))
            run_id = str(data.get("load_run", ""))
            down_file = up_file.parent / f"{cloud}_down.json"
            if down_file.exists():
                continue
            started = datetime.fromisoformat(str(data["started_utc"]))
            age_min = (now - started).total_seconds() / 60.0
            if age_min > max_age_minutes:
                expired.append(run_id)
    return {
        "cloud": cloud,
        "max_age_minutes": max_age_minutes,
        "expired_undestroyed_runs": expired,
        "checked_utc": now.isoformat(),
    }


def run_timed_cloud_cycle(
    *,
    cloud: str,
    load_run: str = "live",
    var_file: Path | None = None,
    iterations: int = 3,
    skip_workload_http: bool = False,
) -> dict[str, Any]:
    """Run N repeated timed stand-up, migrate/seed, acceptance/load, destroy, and residue-sweep cycles."""
    forecast = forecast_run(cloud=cloud, duration_minutes=20.0, estimated_requests=3600)
    if not forecast.within_budget_cap:
        raise RuntimeError(f"Pre-flight forecast exceeded $5 budget cap: ${forecast.total_usd:.2f}")

    runs_summary: list[dict[str, Any]] = []
    short_sha = git_commit_sha()[:7]
    for idx in range(1, iterations + 1):
        iter_id = f"{load_run[:8]}r{idx}"
        up_rec: dict[str, Any] | None = None
        accept_ok = False
        try:
            up_rec = stand_up_stack(cloud=cloud, load_run=iter_id, var_file=var_file)
            outputs = dict(up_rec.get("outputs", {}))
            if not skip_workload_http:
                run_migration_and_seed_jobs(cloud=cloud, load_run=iter_id, outputs=outputs)
                cr_url = str(_output_val(outputs, "citeright_uri", "") or "")
                db_url = str(_output_val(outputs, "dutybound_uri", "") or "")
                ui_url = str(_output_val(outputs, "controlroom_uri", "") or "")
                if not cr_url and _output_val(outputs, "alb_dns_name"):
                    alb = f"https://{_output_val(outputs, 'alb_dns_name')}"
                    cr_url, db_url, ui_url = alb, alb, alb
                if cr_url and db_url:
                    from samestack.runner.accept import run_acceptance_suite

                    acc = asyncio.run(
                        run_acceptance_suite(
                            citeright_url=cr_url,
                            dutybound_url=db_url,
                            controlroom_url=ui_url or None,
                            cloud=cloud,
                            mode="live_http",
                        )
                    )
                    accept_ok = bool(acc.get("all_passed", False))
        finally:
            down_rec = tear_down_stack(cloud=cloud, load_run=iter_id, var_file=var_file)
            res_rec = sweep_residue(cloud=cloud, load_run=iter_id)

        up_min = float(up_rec["duration_minutes"]) if up_rec else 0.0
        down_min = float(down_rec["duration_minutes"])
        runs_summary.append(
            {
                "load_run": iter_id,
                "up_min": up_min,
                "down_min": down_min,
                "zero_residue": bool(res_rec["zero_residue"]),
                "accept_passed": accept_ok,
                "within_30_min": up_min < 30.0 and down_min < 30.0,
            }
        )

    day_tag = f"{datetime.now(UTC).date().isoformat()}-{short_sha}"
    out_dir = REPO_ROOT / f"results/timing_{cloud}" / day_tag
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": "1.0.0",
        "cloud": cloud,
        "runs": len(runs_summary),
        "max_up_min": max((r["up_min"] for r in runs_summary), default=0.0),
        "max_down_min": max((r["down_min"] for r in runs_summary), default=0.0),
        "zero_residue_all": all(r["zero_residue"] for r in runs_summary),
        "all_within_30_min": all(r["within_30_min"] for r in runs_summary),
        "iterations": runs_summary,
        "timestamp": datetime.now(UTC).isoformat(),
        "commit": short_sha,
    }
    (out_dir / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
