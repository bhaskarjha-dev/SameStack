"""Unified SameStack CLI entrypoint driving setup, data, demo, eval, drift, lifecycle, cost, and evidence."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from samestack.config import REPO_ROOT, git_commit_sha

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from samestack.cost.reconcile import forecast_run, reconcile_billing
from samestack.evidence.compiler import write_evidence_and_update_readme
from samestack.load.driver import run_async_load
from samestack.runner.accept import run_acceptance_suite
from samestack.runner.drift import check_iac_drift, resolve_iac_tool
from samestack.runner.lifecycle import (
    reap_expired_runs,
    run_timed_cloud_cycle,
    stand_up_stack,
    sweep_residue,
    tear_down_stack,
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_http_ok(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.5)
            if r.status_code == 200:
                return
        except httpx.HTTPError as exc:
            last_err = exc
        time.sleep(0.25)
    raise RuntimeError(f"Service did not become healthy at {url} within {timeout_s}s ({last_err})")


def _run_local_three_service_demo() -> int:
    """Launch CiteRight, Dutybound, ToolSandbox, and ControlRoom Next.js UI locally and run 30-case assembly."""
    from workloads.db.seed_c1 import build_c1_seed

    build_c1_seed()
    cr_port = _free_port()
    db_port = _free_port()
    tools_port = _free_port()
    ui_port = _free_port()

    base_env = os.environ.copy()
    base_env.update(
        {
            "REPLAY_MODE": "1",
            "SAMESTACK_AUTH_MODE": "dev-insecure",
            "SAMESTACK_CLOUD": "local",
            "PYTHONUNBUFFERED": "1",
            "CITERIGHT_URL": f"http://127.0.0.1:{cr_port}",
            "DUTYBOUND_URL": f"http://127.0.0.1:{db_port}",
            "TOOL_SANDBOX_URL": f"http://127.0.0.1:{tools_port}",
        }
    )

    tools_env = {k: v for k, v in base_env.items() if "KEY" not in k and "DATABASE" not in k}
    tools_env["PORT"] = str(tools_port)

    cr_env = dict(base_env)
    cr_env["PORT"] = str(cr_port)

    db_env = dict(base_env)
    db_env["PORT"] = str(db_port)

    ui_env = dict(base_env)
    ui_env["PORT"] = str(ui_port)

    pnpm_cmd = "pnpm.cmd" if os.name == "nt" else "pnpm"
    procs: list[subprocess.Popen[bytes]] = []
    try:
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "workloads.dutybound_ref.cli", "tools"],
                cwd=REPO_ROOT,
                env=tools_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "workloads.citeright_ref.cli", "serve"],
                cwd=REPO_ROOT,
                env=cr_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "workloads.dutybound_ref.cli", "serve"],
                cwd=REPO_ROOT,
                env=db_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
        procs.append(
            subprocess.Popen(
                [pnpm_cmd, "--dir", "workloads/controlroom_ref", "start", "-p", str(ui_port)],
                cwd=REPO_ROOT,
                env=ui_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )

        _wait_http_ok(f"http://127.0.0.1:{tools_port}/readyz")
        _wait_http_ok(f"http://127.0.0.1:{cr_port}/readyz")
        _wait_http_ok(f"http://127.0.0.1:{db_port}/readyz")
        _wait_http_ok(f"http://127.0.0.1:{ui_port}/api/readyz", timeout_s=25.0)

        day_tag = f"{datetime.now(UTC).date().isoformat()}-{git_commit_sha()[:7]}"
        out_dir = REPO_ROOT / "results/assembly" / day_tag
        report = asyncio.run(
            run_acceptance_suite(
                citeright_url=f"http://127.0.0.1:{cr_port}",
                dutybound_url=f"http://127.0.0.1:{db_port}",
                controlroom_url=f"http://127.0.0.1:{ui_port}",
                cloud="local",
                mode="local_http_three_service",
                output_dir=out_dir,
            )
        )

        usage_path = REPO_ROOT / "results/usage/demo-local.jsonl"
        load_sum = asyncio.run(
            run_async_load(
                citeright_url=f"http://127.0.0.1:{cr_port}",
                dutybound_url=f"http://127.0.0.1:{db_port}",
                load_run="demo-local",
                cloud="local",
                concurrency=4,
                rounds=2,
                requests_per_round=6,
                usage_log_path=usage_path,
                mode="local_http",
            )
        )
        print(
            f"[demo] 3-service HTTP assembly: {report['passed']}/{report['total']} cases passed; "
            f"load_driver: {load_sum.succeeded}/{load_sum.total_requests} ok "
            f"(p50={load_sum.p50_ms}ms, p95={load_sum.p95_ms}ms)."
        )
        return 0 if report["all_passed"] and load_sum.failed == 0 else 1
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


def _detect_local_engineroom(
    *,
    preferred_model: str | None = None,
) -> tuple[str | None, str | None, subprocess.Popen[bytes] | None]:
    """Probe local EngineRoom OpenAI-compat servers (vLLM :8088, Ollama :11434) without spawning external calls."""
    env_url = os.getenv("ENGINE_BASE_URL", "").strip()
    env_model = preferred_model or os.getenv("ENGINE_MODEL", "").strip()
    candidates = [u for u in (env_url, "http://127.0.0.1:8088/v1", "http://127.0.0.1:11434/v1") if u]
    preferred_order = [env_model] if env_model else []
    preferred_order.extend(["Qwen/Qwen3-4B-Instruct", "qwen3:8b", "gemma4:e4b", "qwen3-vl:8b", "qwen3-vl:4b"])

    def _probe(url: str) -> list[str] | None:
        try:
            r = httpx.get(f"{url.rstrip('/')}/models", timeout=2.5)
            if r.status_code == 200:
                data = r.json()
                ids = [str(m.get("id", "")) for m in data.get("data", []) if m.get("id")]
                if ids:
                    return ids
        except (httpx.HTTPError, ValueError):
            pass
        return None

    for base_url in candidates:
        ids = _probe(base_url)
        if ids:
            chosen = next((m for m in preferred_order if m in ids), ids[0])
            return base_url, chosen, None

    ollama_exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
    if not ollama_exe.exists():
        which_ollama = shutil.which("ollama")
        if which_ollama:
            ollama_exe = Path(which_ollama)
    if ollama_exe.exists():
        proc = subprocess.Popen(
            [str(ollama_exe), "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            ids = _probe("http://127.0.0.1:11434/v1")
            if ids:
                chosen = next((m for m in preferred_order if m in ids), ids[0])
                return "http://127.0.0.1:11434/v1", chosen, proc
            time.sleep(0.3)
        proc.terminate()
    return None, None, None


def _detect_gpu_hardware(model_name: str | None) -> str:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return "Local profile (EngineRoom OpenAI-compat / zero egress)"
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        gpu = proc.stdout.strip().splitlines()[0].strip() if proc.returncode == 0 and proc.stdout.strip() else ""
        if gpu and model_name:
            return f"{gpu} ({model_name})"
        if gpu:
            return gpu
    except (OSError, subprocess.SubprocessError):
        pass
    return "Local profile (EngineRoom OpenAI-compat / zero egress)"


def _run_selfhosted_eval(
    *, force_live: bool = False, force_offline: bool = False, model: str | None = None
) -> int:
    from workloads.citeright_ref.app import create_citeright_app
    from workloads.dutybound_ref.app import create_dutybound_app

    from samestack.runner.egress_guard import EgressMonitor, verify_selfhosted_config

    os.environ["MODELS_CONFIG_PATH"] = "configs/models.selfhosted.yaml"
    os.environ["SAMESTACK_AUTH_MODE"] = "dev-insecure"

    spawned_proc: subprocess.Popen[bytes] | None = None
    try:
        live_url, live_model, spawned_proc = (
            (None, None, None) if force_offline else _detect_local_engineroom(preferred_model=model)
        )
        if force_live and (not live_url or not live_model):
            raise RuntimeError(
                "Self-hosted --live requested, but no local EngineRoom OpenAI-compatible server is reachable."
            )

        if live_url and live_model:
            os.environ["REPLAY_MODE"] = "0"
            os.environ["ENGINE_BASE_URL"] = live_url
            os.environ["ENGINE_MODEL"] = live_model
            os.environ.setdefault("SAMESTACK_HTTP_TIMEOUT_S", "90.0")
            eval_mode = "live_local_gpu"
            hardware = _detect_gpu_hardware(live_model)
        else:
            os.environ["REPLAY_MODE"] = "1"
            eval_mode = "self_hosted_offline_replay"
            hardware = "Local profile (EngineRoom offline replay / zero egress)"

        audit = verify_selfhosted_config()
        cr_app = create_citeright_app()
        db_app = create_dutybound_app(citeright_app=cr_app)

        day_tag = f"{datetime.now(UTC).date().isoformat()}-{git_commit_sha()[:7]}"
        out_dir = REPO_ROOT / "results/self-hosted" / day_tag

        async def _eval_and_close() -> dict[str, Any]:
            try:
                return await run_acceptance_suite(
                    citeright_url="http://citeright.local",
                    dutybound_url="http://dutybound.local",
                    citeright_app=cr_app,
                    dutybound_app=db_app,
                    cloud="local",
                    mode=eval_mode,
                    output_dir=out_dir,
                )
            finally:
                await db_app.state.store.close()
                await cr_app.state.store.close()

        with EgressMonitor() as monitor:
            report = asyncio.run(_eval_and_close())
        external_hosts = sorted(set(audit.external_destinations) | set(monitor.external_destinations))
        egress_ok = audit.passed and monitor.passed
        merged = {
            **report,
            "external_destinations": len(external_hosts),
            "external_hosts": external_hosts,
            "local_inference_requests": monitor.total_local_requests,
            "egress_passed": egress_ok,
            "engine_base_url": live_url,
            "engine_model": live_model,
            "hardware": hardware,
        }
        (out_dir / "results.json").write_text(json.dumps(merged, indent=2), encoding="utf-8")
        print(
            f"[eval:self-hosted] mode={eval_mode} model={live_model or 'offline-replay'} "
            f"egress_external={len(external_hosts)} local_lookups={monitor.total_local_requests} "
            f"cases={report['passed']}/{report['total']}"
        )
        return 0 if egress_ok and report["all_passed"] else 1
    finally:
        if spawned_proc is not None:
            spawned_proc.terminate()
            try:
                spawned_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                spawned_proc.kill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="samestack", description="SameStack multi-cloud CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("data", help="Generate deterministic C1 corpus seed")
    sub.add_parser("demo", help="Run 3-service local assembly + e2e suite")
    sub.add_parser("evidence", help="Compile C8 evidence.json and update README.md")

    p_eval = sub.add_parser("eval", help="Run profile evaluation")
    p_eval.add_argument("--profile", default="self-hosted")
    p_eval.add_argument("--live", action="store_true", help="Require live local EngineRoom GPU endpoint")
    p_eval.add_argument("--offline", action="store_true", help="Force deterministic offline replay mode")
    p_eval.add_argument("--model", default=None, help="Override ENGINE_MODEL for local EngineRoom run")

    p_fc = sub.add_parser("forecast", help="Run ex-ante cost forecast")
    p_fc.add_argument("--cloud", default="gcp", choices=["gcp", "aws"])
    p_fc.add_argument("--profile", default="standard")

    p_up = sub.add_parser("up", help="Stand up timed cloud stack")
    p_up.add_argument("--cloud", required=True, choices=["gcp", "aws"])
    p_up.add_argument("--run", default=None)
    p_up.add_argument("--var-file", type=Path, default=None)

    p_load = sub.add_parser("load", help="Run async load suite")
    p_load.add_argument("--cloud", required=True, choices=["gcp", "aws", "local"])
    p_load.add_argument("--run", default="manual-run")
    p_load.add_argument("--citeright-url", default="http://127.0.0.1:8000")
    p_load.add_argument("--dutybound-url", default="http://127.0.0.1:8001")

    p_acc = sub.add_parser("accept", help="Run 30-case acceptance matrix")
    p_acc.add_argument("--cloud", required=True, choices=["gcp", "aws", "local"])
    p_acc.add_argument("--citeright-url", default="http://127.0.0.1:8000")
    p_acc.add_argument("--dutybound-url", default="http://127.0.0.1:8001")
    p_acc.add_argument("--controlroom-url", default=None)

    p_down = sub.add_parser("down", help="Tear down timed cloud stack")
    p_down.add_argument("--cloud", required=True, choices=["gcp", "aws"])
    p_down.add_argument("--run", required=True)
    p_down.add_argument("--var-file", type=Path, default=None)

    p_res = sub.add_parser("residue", help="Verify zero residual cloud resources")
    p_res.add_argument("--cloud", required=True, choices=["gcp", "aws"])
    p_res.add_argument("--run", required=True)

    p_run = sub.add_parser("run", help="Run N timed stand-up, verify, destroy, and residue-sweep cycles")
    p_run.add_argument("--cloud", required=True, choices=["gcp", "aws"])
    p_run.add_argument("--run", default="live")
    p_run.add_argument("--iterations", type=int, default=3)
    p_run.add_argument("--var-file", type=Path, default=None)
    p_run.add_argument("--skip-workload-http", action="store_true")

    p_reap = sub.add_parser("ttl-reap", help="Check expired undestroyed runs")
    p_reap.add_argument("--cloud", required=True, choices=["gcp", "aws"])
    p_reap.add_argument("--max-age-minutes", type=int, default=45)

    p_rec = sub.add_parser("reconcile", help="Reconcile predicted cost vs billing export in DuckDB")
    p_rec.add_argument("--run", default="cm2-smoke")
    p_rec.add_argument("--cloud", default="gcp", choices=["gcp", "aws"])
    p_rec.add_argument("--billing-csv", type=Path, default=None)
    p_rec.add_argument("--usage-jsonl", type=Path, default=None)
    p_rec.add_argument("--destroy-utc", default="2026-11-28T23:59:59Z")
    p_rec.add_argument("--duration-minutes", type=float, default=20.0)

    p_drift = sub.add_parser("drift", help="Run IaC drift check (C5)")
    p_drift.add_argument("--cloud", default="gcp", choices=["gcp", "aws"])
    p_drift.add_argument("--tool", default="tofu", choices=["tofu", "terraform"])

    args = parser.parse_args(argv)

    if args.command == "data":
        from workloads.db.seed_c1 import build_c1_seed

        m = build_c1_seed()
        print(f"[data] Generated {m['snapshot_tag']} ({len(m['documents'])} docs, {len(m['clauses'])} clauses)")
        return 0

    if args.command == "demo":
        return _run_local_three_service_demo()

    if args.command == "eval":
        if args.profile == "self-hosted":
            return _run_selfhosted_eval(
                force_live=bool(args.live),
                force_offline=bool(args.offline),
                model=args.model,
            )
        print(f"[eval] Unsupported profile: {args.profile}")
        return 1

    if args.command == "forecast":
        rep = forecast_run(cloud=args.cloud, profile=args.profile)
        print(json.dumps(rep.to_dict(), indent=2))
        return 0 if rep.within_budget_cap else 1

    if args.command == "up":
        run_id = args.run or f"run-{datetime.now(UTC).strftime('%Y%m%d%H%M')}"
        res = stand_up_stack(cloud=args.cloud, load_run=run_id, var_file=args.var_file)
        print(json.dumps(res, indent=2))
        return 0 if res["within_30_min"] else 1

    if args.command == "load":
        out = asyncio.run(
            run_async_load(
                citeright_url=args.citeright_url,
                dutybound_url=args.dutybound_url,
                load_run=args.run,
                cloud=args.cloud,
                usage_log_path=REPO_ROOT / "results/usage" / f"{args.run}.jsonl",
                mode="live_http",
            )
        )
        print(json.dumps(out.to_dict(), indent=2))
        return 0 if out.failed == 0 else 1

    if args.command == "accept":
        day_tag = f"{datetime.now(UTC).date().isoformat()}-{git_commit_sha()[:7]}"
        res = asyncio.run(
            run_acceptance_suite(
                citeright_url=args.citeright_url,
                dutybound_url=args.dutybound_url,
                controlroom_url=args.controlroom_url,
                cloud=args.cloud,
                mode="live_http",
                output_dir=REPO_ROOT / "results/accept" / day_tag,
            )
        )
        print(json.dumps(res, indent=2))
        return 0 if res["all_passed"] else 1

    if args.command == "down":
        res = tear_down_stack(cloud=args.cloud, load_run=args.run, var_file=args.var_file)
        print(json.dumps(res, indent=2))
        return 0 if res["within_30_min"] else 1

    if args.command == "residue":
        res = sweep_residue(cloud=args.cloud, load_run=args.run)
        print(json.dumps(res, indent=2))
        return 0 if res["zero_residue"] else 1

    if args.command == "run":
        res = run_timed_cloud_cycle(
            cloud=args.cloud,
            load_run=args.run,
            var_file=args.var_file,
            iterations=args.iterations,
            skip_workload_http=bool(args.skip_workload_http),
        )
        print(json.dumps(res, indent=2))
        return 0 if res["zero_residue_all"] and res["all_within_30_min"] else 1

    if args.command == "ttl-reap":
        res = reap_expired_runs(cloud=args.cloud, max_age_minutes=args.max_age_minutes)
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "reconcile":
        run_id = args.run
        billing_csv = args.billing_csv or (REPO_ROOT / "cost/fixtures/bq_sample.csv")
        usage_jsonl = args.usage_jsonl or (REPO_ROOT / "cost/fixtures/usage_sample.jsonl")
        out_dir = REPO_ROOT / "results/reconcile" / run_id
        res = reconcile_billing(
            cloud=args.cloud,
            load_run=run_id,
            billing_csv_path=billing_csv,
            usage_jsonl_path=usage_jsonl,
            destroy_utc=args.destroy_utc,
            duration_minutes=args.duration_minutes,
            output_dir=out_dir,
            mode="fixture_smoke" if run_id == "cm2-smoke" else "live",
        )
        print(json.dumps(res, indent=2))
        return 0 if res["within_15_pct"] and res["zero_post_destroy_charges"] else 1

    if args.command == "drift":
        day_tag = f"{datetime.now(UTC).date().isoformat()}-{git_commit_sha()[:7]}"
        _ = resolve_iac_tool(args.tool)
        res = check_iac_drift(
            cloud=args.cloud,
            preferred_tool=args.tool,
            output_path=REPO_ROOT / "results/drift" / f"{args.cloud}-{day_tag}.json",
        )
        print(json.dumps(res, indent=2))
        return 0 if res["status"] in {"clean", "plan_skipped_no_creds"} else res["exit_code"]

    if args.command == "evidence":
        ev = write_evidence_and_update_readme()
        print(f"[evidence] Generated evidence.json with {len(ev['rows'])} schema-valid rows.")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
