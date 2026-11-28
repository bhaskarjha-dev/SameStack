"""End-to-end 30-case assembly verification across CiteRight, Dutybound, and load driver."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from workloads.citeright_ref.app import create_citeright_app
from workloads.dutybound_ref.app import create_dutybound_app

from samestack.load.driver import run_async_load
from samestack.runner.accept import run_acceptance_suite


@pytest.mark.anyio
async def test_e2e_30_cases_and_async_load(tmp_path: Path) -> None:
    os.environ["REPLAY_MODE"] = "1"
    os.environ["SAMESTACK_AUTH_MODE"] = "dev-insecure"

    cr_app = create_citeright_app()
    db_app = create_dutybound_app(citeright_app=cr_app)

    try:
        accept = await run_acceptance_suite(
            citeright_url="http://citeright.local",
            dutybound_url="http://dutybound.local",
            citeright_app=cr_app,
            dutybound_app=db_app,
            cloud="local",
            mode="pytest_asgi",
        )
        assert accept["passed"] == 30
        assert accept["all_passed"] is True

        usage_log = tmp_path / "usage.jsonl"
        load_sum = await run_async_load(
            citeright_url="http://citeright.local",
            dutybound_url="http://dutybound.local",
            load_run="pytest-e2e",
            concurrency=4,
            rounds=2,
            requests_per_round=4,
            usage_log_path=usage_log,
            citeright_app=cr_app,
            dutybound_app=db_app,
            mode="pytest_asgi",
        )
        assert load_sum.failed == 0
        assert load_sum.dutybound_approved_runs == 2
        assert usage_log.exists()
    finally:
        await db_app.state.store.close()
        await cr_app.state.store.close()
