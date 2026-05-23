"""Isolated no-role tool sandbox container (create_ticket, send_notification with idempotency keys)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


class ToolExecRequest(BaseModel):
    tool_name: str = Field(pattern="^(create_ticket|send_notification)$")
    tenant_id: str
    run_id: str
    approval_id: str
    action_hash: str = Field(pattern="^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=8)
    fields: dict[str, Any] = Field(default_factory=dict)


@dataclass(slots=True)
class ToolSandboxState:
    ledger: dict[str, dict[str, Any]] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)

    def execute(self, req: ToolExecRequest) -> dict[str, Any]:
        if req.idempotency_key in self.ledger:
            prev = dict(self.ledger[req.idempotency_key])
            prev["replayed"] = True
            return prev
        seq = self.counters.get(req.tenant_id, 0) + 1
        self.counters[req.tenant_id] = seq
        ticket_id = f"TKT-{req.tenant_id.upper()}-{seq:04d}"
        res = {
            "status": "ok",
            "tool_name": req.tool_name,
            "ticket_id": ticket_id,
            "approval_id": req.approval_id,
            "action_hash": req.action_hash,
            "idempotency_key": req.idempotency_key,
            "replayed": False,
        }
        self.ledger[req.idempotency_key] = res
        return res


def create_tool_sandbox_app(state: ToolSandboxState | None = None) -> FastAPI:
    sandbox = state or ToolSandboxState()
    app = FastAPI(title="Dutybound No-Role Tool Sandbox", version="0.1.0")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "dutybound-tools"}

    @app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        # Verify isolation invariant: zero DB DSN or LLM API keys inside tool sandbox.
        leaked_vars = [
            k
            for k in (
                "DATABASE_URL",
                "DATABASE_ADMIN_URL",
                "GEMINI_API_KEY",
                "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY",
            )
            if os.getenv(k)
        ]
        if leaked_vars:
            raise HTTPException(status_code=500, detail=f"Sandbox privilege violation: {leaked_vars}")
        return {"status": "ready", "isolated": True, "cloud_role": "none"}

    @app.post("/v1/execute")
    async def execute_tool(req: ToolExecRequest) -> dict[str, Any]:
        return sandbox.execute(req)

    return app


tool_app = create_tool_sandbox_app()
