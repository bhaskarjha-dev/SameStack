"""Workload isolation, MCP, A2A working state, and no-role tool sandbox tests."""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient
from workloads.citeright_ref.app import create_citeright_app
from workloads.dutybound_ref.app import create_dutybound_app, map_run_state_to_a2a
from workloads.dutybound_ref.tool_sandbox import create_tool_sandbox_app

from samestack.runner.egress_guard import verify_selfhosted_config


def test_cross_tenant_isolation() -> None:
    os.environ["REPLAY_MODE"] = "1"
    os.environ["SAMESTACK_AUTH_MODE"] = "dev-insecure"
    with TestClient(create_citeright_app()) as cr:
        hdr_a = {"x-samestack-tenant": "tenant_a", "x-samestack-sub": "a@synthetic.local"}
        hdr_b = {"x-samestack-tenant": "tenant_b", "x-samestack-sub": "b@synthetic.local"}

        # Tenant A reads its own internal policy passage
        ok_resp = cr.post(
            "/mcp",
            headers=hdr_a,
            json={
                "jsonrpc": "2.0",
                "id": "1",
                "method": "tools/call",
                "params": {"name": "get_passage", "arguments": {"passage_id": "tenant-a-policy-2026#2.1"}},
            },
        )
        ok_body = json.loads(ok_resp.json()["result"]["content"][0]["text"])
        assert ok_body["found"] is True

        # Tenant B gets exact fail-closed not found (no existence oracle)
        deny_resp = cr.post(
            "/mcp",
            headers=hdr_b,
            json={
                "jsonrpc": "2.0",
                "id": "2",
                "method": "tools/call",
                "params": {"name": "get_passage", "arguments": {"passage_id": "tenant-a-policy-2026#2.1"}},
            },
        )
        deny_body = json.loads(deny_resp.json()["result"]["content"][0]["text"])
        assert deny_body["found"] is False
        assert deny_body["error"] == "not found"


def test_tool_sandbox_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_ADMIN_URL", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    tools = TestClient(create_tool_sandbox_app())
    r = tools.get("/readyz")
    assert r.status_code == 200
    assert r.json()["isolated"] is True

    exec_payload = {
        "tool_name": "create_ticket",
        "tenant_id": "tenant_a",
        "run_id": "run-1",
        "approval_id": "apr-1",
        "action_hash": "a" * 64,
        "idempotency_key": "idem-12345678",
        "fields": {"control_id": "CTL-A-01"},
    }
    first = tools.post("/v1/execute", json=exec_payload).json()
    second = tools.post("/v1/execute", json=exec_payload).json()
    assert first["replayed"] is False
    assert second["replayed"] is True
    assert first["ticket_id"] == second["ticket_id"]


def test_a2a_approval_state_is_working_and_selfhosted_zero_egress() -> None:
    assert map_run_state_to_a2a("awaiting_approval", needs_bu_clarification=False) == "working"
    assert map_run_state_to_a2a("awaiting_approval", needs_bu_clarification=True) == "input-required"

    audit = verify_selfhosted_config()
    assert audit.passed is True
    assert audit.external_destinations == []

    cr_app = create_citeright_app()
    db_client = TestClient(create_dutybound_app(citeright_app=cr_app))
    card = db_client.get("/.well-known/agent-card.json").json()
    assert card["protocolVersion"] == "1.0"
