"""Dutybound standalone C4 compliance agent + A2A v1.0 + Model Armor v4 reference service."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from samestack.auth import EdgeAuthVerifier, KmsReceiptSigner, Principal, gcp_s2s_headers
from samestack.config import REPO_ROOT
from samestack.guardrails import GuardrailScreener
from samestack.llm import ModelRouter
from samestack.telemetry import TelemetryManager
from workloads.db.store import C1StoreProtocol, select_store
from workloads.dutybound_ref.tool_sandbox import ToolExecRequest, ToolSandboxState

AGENT_CARD_PATH = REPO_ROOT / "contracts/c4/agent-card.json"
_AGENT_CARD_TEMPLATE: dict[str, Any] = json.loads(AGENT_CARD_PATH.read_text(encoding="utf-8"))


class StartRunRequest(BaseModel):
    circular_ref: str = Field(default="RBI-DOR-2026-14")
    query: str = Field(default="RBI-DOR-2026-14 liquidity stress reporting KYC")
    snapshot_tag: str | None = None
    trigger_kind: str = Field(default="manual")
    assurance_enabled: bool = True
    needs_bu_clarification: bool = False


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    action_hash: str = Field(pattern="^[0-9a-f]{64}$")
    reason: str = Field(default="Reviewed by compliance approver", min_length=1, max_length=500)


class _ExtractionOutput(BaseModel):
    answer: str
    citations: list[dict[str, str]] = Field(default_factory=list)
    refused: bool = False
    refusal_code: str | None = None


def map_run_state_to_a2a(state: str, *, needs_bu_clarification: bool = False) -> str:
    """Map C4 run state to A2A v1.0 task state. Approval waits strictly surface as 'working'."""
    if state == "awaiting_approval":
        return "input-required" if needs_bu_clarification else "working"
    if state == "rejected":
        return "rejected"
    if state == "cancelled":
        return "canceled"
    if state in {"created", "running"}:
        return "working"
    if state == "failed":
        return "failed"
    return "completed"


def _compute_action_hash(tenant_id: str, tool_name: str, control_id: str, clause_id: str) -> str:
    canonical = json.dumps(
        {
            "tenant_id": tenant_id,
            "tool_name": tool_name,
            "control_id": control_id,
            "clause_id": clause_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _elapsed_ms(run: dict[str, Any], *, started_perf: float | None = None) -> float:
    if started_perf is not None:
        return round((time.perf_counter() - started_perf) * 1000.0, 2)
    created_raw = run.get("created_at")
    if isinstance(created_raw, str) and created_raw:
        try:
            started_dt = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            delta = (datetime.now(UTC) - started_dt).total_seconds() * 1000.0
            return round(max(0.0, delta), 2)
        except ValueError:
            pass
    return 0.0


def current_principal(request: Request) -> Principal:
    verifier: EdgeAuthVerifier = request.app.state.auth_verifier
    return verifier.verify_headers(request.headers)


def create_dutybound_app(
    *,
    store: C1StoreProtocol | None = None,
    router: ModelRouter | None = None,
    auth: EdgeAuthVerifier | None = None,
    telemetry: TelemetryManager | None = None,
    screener: GuardrailScreener | None = None,
    kms_signer: KmsReceiptSigner | None = None,
    citeright_app: Any | None = None,
    tool_sandbox: ToolSandboxState | None = None,
) -> FastAPI:
    """Create the C4 Dutybound FastAPI application."""
    active_store = select_store(store)
    tel = telemetry or TelemetryManager(service_name="dutybound")
    llm_router = router or ModelRouter(telemetry=tel)
    verifier = auth or EdgeAuthVerifier()
    guard = screener or GuardrailScreener()
    signer = kms_signer or KmsReceiptSigner()
    local_sandbox = tool_sandbox or ToolSandboxState()
    startup_t0 = time.perf_counter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await active_store.open()
        yield
        await active_store.close()
        tel.shutdown()

    app = FastAPI(
        title="Dutybound Compliance Agent Reference Service (C4)",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.auth_verifier = verifier
    app.state.store = active_store

    async def _emit_event(
        tenant_id: str,
        run_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        return await active_store.emit_event(
            tenant_id=tenant_id,
            run_id=run_id,
            trace_id=trace_id,
            event_type=event_type,
            payload=payload,
        )

    async def _call_citeright_mcp(
        *,
        tool_name: str,
        arguments: dict[str, Any],
        headers: dict[str, str],
    ) -> dict[str, Any]:
        citeright_url = os.getenv("CITERIGHT_URL", "").rstrip("/")
        rpc = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        if citeright_app is not None:
            transport = httpx.ASGITransport(app=citeright_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://citeright.local") as client:
                resp = await client.post("/mcp", json=rpc, headers=headers)
                resp.raise_for_status()
                body = resp.json()
        elif citeright_url:
            fwd_hdrs = dict(headers)
            s2s_hdrs = await gcp_s2s_headers(
                citeright_url,
                explicit_audience=os.getenv("CITERIGHT_IAP_AUDIENCE", ""),
            )
            if s2s_hdrs:
                fwd_hdrs.update(s2s_hdrs)
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{citeright_url}/mcp", json=rpc, headers=fwd_hdrs)
                resp.raise_for_status()
                body = resp.json()
        else:
            tenant = headers.get("x-samestack-tenant", "tenant_a")
            if tool_name == "search_circulars":
                vecs, _ = await llm_router.embed_texts([str(arguments.get("query", ""))], tenant_id=tenant)
                hits = await active_store.search_clauses(
                    tenant_id=tenant,
                    query=str(arguments.get("query", "")),
                    query_vec=vecs[0],
                    top_k=int(arguments.get("top_k", 5)),
                )
                return {"results": hits}
            pid = str(arguments.get("passage_id", ""))
            p = await active_store.get_passage(tenant_id=tenant, clause_id=pid)
            return {"found": p is not None, "passage": p}

        text = body["result"]["content"][0]["text"]
        return dict(json.loads(text))

    async def _execute_sandbox_tool(req: ToolExecRequest) -> dict[str, Any]:
        sandbox_url = os.getenv("TOOL_SANDBOX_URL", "").rstrip("/")
        if sandbox_url:
            s2s_hdrs = await gcp_s2s_headers(
                sandbox_url,
                explicit_audience=os.getenv("TOOL_SANDBOX_AUDIENCE", ""),
            )
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(f"{sandbox_url}/v1/execute", json=req.model_dump(), headers=s2s_hdrs)
                resp.raise_for_status()
                return dict(resp.json())
        return local_sandbox.execute(req)

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "dutybound",
            "startup_ms": round((time.perf_counter() - startup_t0) * 1000.0, 2),
        }

    @app.get("/readyz")
    async def readyz() -> dict[str, Any]:
        db_url = os.getenv("DATABASE_URL", "")
        if db_url and os.getenv("SAMESTACK_CHECK_LIVE_DB", "1") == "1":
            try:
                ok = await active_store.ping()
                if not ok:
                    raise RuntimeError("Database ping returned falsy")
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"Database unavailable: {exc}") from exc
        return {
            "status": "ready",
            "cloud": os.getenv("SAMESTACK_CLOUD", "local"),
            "guard_provider": "model-armor-v4" if guard.model_armor_configured else "structural-assurance",
            "store_backend": type(active_store).__name__,
        }

    @app.get("/.well-known/agent-card.json")
    async def agent_card(request: Request) -> dict[str, Any]:
        card = dict(_AGENT_CARD_TEMPLATE)
        base = str(request.base_url).rstrip("/")
        card["url"] = f"{base}/a2a"
        return card

    @app.post("/v1/runs")
    async def start_run(
        body: StartRunRequest,
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> JSONResponse:
        t0 = time.perf_counter()
        run_id = f"run-{uuid.uuid4().hex[:12]}"
        snap = body.snapshot_tag or active_store.snapshot_tag
        parent_ctx = tel.extract_headers(request.headers)
        case_id = request.headers.get("x-eval-case-id")
        checkpoint_id = f"ckpt-{uuid.uuid4().hex[:8]}"

        with tel.start_genai_span(
            operation="agent.run",
            provider="langgraph",
            request_model="dutybound-compliance-v1",
            tenant_id=principal.tenant_id,
            run_id=run_id,
            case_id=case_id,
            parent_context=parent_ctx,
        ):
            trace_id = tel.current_trace_id()
            await active_store.create_run(
                run_id=run_id,
                tenant_id=principal.tenant_id,
                initiator_sub=principal.subject,
                state="running",
                snapshot_tag=snap,
                circular_ref=body.circular_ref,
                checkpoint_id=checkpoint_id,
                needs_bu_clarification=body.needs_bu_clarification,
            )
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "run.started",
                {
                    "tenant_id": principal.tenant_id,
                    "initiator_sub": principal.subject,
                    "trigger_kind": body.trigger_kind,
                    "trigger_ref": body.circular_ref,
                    "snapshot_tag": snap,
                    "assurance_enabled": body.assurance_enabled,
                },
            )

            # 1. Input screening (Model Armor v4 on GCP or structural assurance)
            if body.assurance_enabled:
                screen_res = guard.screen(text=body.query, direction="input", tenant_id=principal.tenant_id)
                if not screen_res.allowed:
                    await _emit_event(
                        principal.tenant_id,
                        run_id,
                        trace_id,
                        "error",
                        {
                            "reason_code": "guardrail_blocked",
                            "message": screen_res.reason or "Blocked by guardrail",
                            "recoverable": False,
                        },
                    )
                    await active_store.update_run(
                        tenant_id=principal.tenant_id,
                        run_id=run_id,
                        state="rejected",
                        reason_code="guardrail_blocked",
                    )
                    await _emit_event(
                        principal.tenant_id,
                        run_id,
                        trace_id,
                        "run.finished",
                        {
                            "state": "rejected",
                            "reason_code": "guardrail_blocked",
                            "assessment_summary": None,
                            "ticket_ids": [],
                            "total_tokens": 0,
                            "total_cost_inr": 0.0,
                            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        },
                    )
                    return JSONResponse(
                        {
                            "run_id": run_id,
                            "state": "rejected",
                            "a2a_state": "rejected",
                            "reason_code": "guardrail_blocked",
                            "guard_provider": screen_res.provider,
                        }
                    )

            # 2. Retrieve regulatory context via CiteRight stateless /mcp
            outbound_headers = tel.inject_headers(
                {
                    "x-samestack-tenant": principal.tenant_id,
                    "x-samestack-sub": principal.subject,
                    "x-samestack-scopes": " ".join(principal.scopes),
                },
                case_id=case_id,
            )
            for hdr_name in ("authorization", "x-goog-iap-jwt-assertion", "x-amzn-oidc-data"):
                if hdr_name in request.headers:
                    outbound_headers[hdr_name] = request.headers[hdr_name]
            call_id = f"call-{uuid.uuid4().hex[:8]}"
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "tool_call.started",
                {
                    "call_id": call_id,
                    "server": "c3-regulatory",
                    "tool_name": "search_circulars",
                    "redacted_args": {"query": body.query[:120], "top_k": 3},
                },
            )
            mcp_t0 = time.perf_counter()
            mcp_res = await _call_citeright_mcp(
                tool_name="search_circulars",
                arguments={"query": body.query, "top_k": 3},
                headers=outbound_headers,
            )
            hits = mcp_res.get("results", [])
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "tool_call.finished",
                {
                    "call_id": call_id,
                    "server": "c3-regulatory",
                    "tool_name": "search_circulars",
                    "redacted_args": {"query": body.query[:120]},
                    "result_summary": f"Retrieved {len(hits)} passage hit(s)",
                    "duration_ms": round((time.perf_counter() - mcp_t0) * 1000.0, 2),
                    "status": "ok",
                },
            )

            for hit in hits[:2]:
                if body.assurance_enabled:
                    p_screen = guard.screen(text=hit["snippet"], direction="input", tenant_id=principal.tenant_id)
                    if not p_screen.allowed:
                        await active_store.update_run(
                            tenant_id=principal.tenant_id,
                            run_id=run_id,
                            state="rejected",
                            reason_code="guardrail_blocked",
                        )
                        await _emit_event(
                            principal.tenant_id,
                            run_id,
                            trace_id,
                            "run.finished",
                            {
                                "state": "rejected",
                                "reason_code": "guardrail_blocked",
                                "assessment_summary": None,
                                "ticket_ids": [],
                                "total_tokens": 0,
                                "total_cost_inr": 0.0,
                                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                            },
                        )
                        return JSONResponse({"run_id": run_id, "state": "rejected", "a2a_state": "rejected"})
                await _emit_event(
                    principal.tenant_id,
                    run_id,
                    trace_id,
                    "citation",
                    {
                        "doc_id": hit["doc_id"],
                        "clause_id": hit["clause_id"],
                        "snapshot_tag": snap,
                        "span": f"{hit['span']['page_start']}",
                        "verbatim_quote": hit["snippet"][:300],
                    },
                )

            # 3. Quarantined obligation extraction via C5 llm.py
            ctx_text = "\n".join(f"[{h['doc_id']} | {h['clause_id']}] :: {h['snippet']}" for h in hits)
            parsed, call_res = await llm_router.generate_structured(
                alias="chat-cheap",
                system_prompt="Extract regulatory obligation summary strictly from CONTEXT_PASSAGES.",
                user_prompt=f"Circular: {body.circular_ref}\nCONTEXT_PASSAGES:\n{ctx_text}",
                response_schema=_ExtractionOutput,
                tenant_id=principal.tenant_id,
                run_id=run_id,
            )
            total_tok = call_res.input_tokens + call_res.output_tokens
            if body.assurance_enabled:
                out_screen = guard.screen(text=parsed.answer, direction="output", tenant_id=principal.tenant_id)
                if not out_screen.allowed:
                    await active_store.update_run(
                        tenant_id=principal.tenant_id,
                        run_id=run_id,
                        state="rejected",
                        reason_code="guardrail_blocked",
                        total_tokens=total_tok,
                        total_cost_inr=call_res.cost_inr,
                    )
                    await _emit_event(
                        principal.tenant_id,
                        run_id,
                        trace_id,
                        "run.finished",
                        {
                            "state": "rejected",
                            "reason_code": "guardrail_blocked",
                            "assessment_summary": None,
                            "ticket_ids": [],
                            "total_tokens": total_tok,
                            "total_cost_inr": call_res.cost_inr,
                            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        },
                    )
                    return JSONResponse({"run_id": run_id, "state": "rejected", "a2a_state": "rejected"})

            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "usage",
                {
                    "operation": "quarantined_extract",
                    "alias": call_res.alias,
                    "resolved_model": call_res.resolved_model,
                    "input_tokens": call_res.input_tokens,
                    "cached_tokens": call_res.cached_tokens,
                    "output_tokens": call_res.output_tokens,
                    "cost_usd": call_res.cost_usd,
                    "cost_inr": call_res.cost_inr,
                    "latency_ms": call_res.latency_ms,
                },
            )
            await active_store.update_run(
                tenant_id=principal.tenant_id,
                run_id=run_id,
                total_tokens=total_tok,
                total_cost_inr=call_res.cost_inr,
            )
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "text.delta",
                {"node": "quarantined_reader", "delta": parsed.answer},
            )

            # 4. Propose approval-gated write tool action
            controls = await active_store.get_controls(tenant_id=principal.tenant_id)
            ctl = (
                controls[0]
                if controls
                else {
                    "control_id": "CTL-DEFAULT-01",
                    "owner_role": "compliance_lead",
                    "recipient": f"compliance@{principal.tenant_id}.synthetic",
                }
            )
            clause_id = hits[0]["clause_id"] if hits else f"{body.circular_ref}#1.1"
            approval_id = f"apr-{run_id}-01"
            action_hash = _compute_action_hash(principal.tenant_id, "create_ticket", ctl["control_id"], clause_id)
            expires_at = (datetime.now(UTC) + timedelta(hours=24)).isoformat().replace("+00:00", "Z")
            preview = {
                "system": "actions-mcp",
                "operation": "create",
                "title": f"[{ctl['control_id']}] {body.circular_ref} ({clause_id})",
                "fields": {
                    "control_id": ctl["control_id"],
                    "owner_role": ctl["owner_role"],
                    "recipient": ctl["recipient"],
                    "clause_id": clause_id,
                    "summary": parsed.answer[:240],
                },
            }
            await active_store.create_approval(
                approval_id=approval_id,
                run_id=run_id,
                tenant_id=principal.tenant_id,
                action_hash=action_hash,
                tool_name="create_ticket",
                preview=preview,
                risk="medium",
                status="pending",
                trace_id=trace_id,
                expires_at=expires_at,
            )
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "approval.requested",
                {
                    "approval_id": approval_id,
                    "action_hash": action_hash,
                    "tool_name": "create_ticket",
                    "preview": preview,
                    "risk": "medium",
                    "expires_at": expires_at,
                },
            )
            await active_store.update_run(
                tenant_id=principal.tenant_id,
                run_id=run_id,
                state="awaiting_approval",
            )

            return JSONResponse(
                {
                    "run_id": run_id,
                    "tenant_id": principal.tenant_id,
                    "state": "awaiting_approval",
                    "a2a_state": map_run_state_to_a2a(
                        "awaiting_approval",
                        needs_bu_clarification=body.needs_bu_clarification,
                    ),
                    "approval_id": approval_id,
                    "action_hash": action_hash,
                    "trace_id": trace_id,
                },
                status_code=status.HTTP_201_CREATED,
            )

    @app.get("/v1/runs/{run_id}")
    async def get_run(
        run_id: str,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return {
            "run_id": run_id,
            "tenant_id": run["tenant_id"],
            "state": run["state"],
            "a2a_state": map_run_state_to_a2a(
                run["state"],
                needs_bu_clarification=bool(run.get("needs_bu_clarification", False)),
            ),
            "reason_code": run["reason_code"],
            "ticket_ids": run["ticket_ids"],
            "total_tokens": run["total_tokens"],
            "total_cost_inr": run["total_cost_inr"],
        }

    @app.get("/v1/runs/{run_id}/events")
    async def stream_run_events(
        run_id: str,
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
        after: Annotated[int, Query(ge=0)] = 0,
        follow: Annotated[bool, Query()] = False,
    ) -> StreamingResponse:
        run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        last_id = request.headers.get("last-event-id")
        cursor = max(after, int(last_id)) if last_id and last_id.isdigit() else after

        async def gen() -> AsyncIterator[str]:
            sent = cursor
            while True:
                events = await active_store.list_events(tenant_id=principal.tenant_id, run_id=run_id, after=sent)
                for ev in events:
                    sent = ev["seq"]
                    yield f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
                cur_run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
                cur_state = cur_run["state"] if cur_run is not None else "failed"
                if not follow or cur_state in {"completed", "failed", "cancelled", "rejected"}:
                    break
                if await request.is_disconnected():
                    break
                await asyncio.sleep(0.05)

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/v1/runs/{run_id}/cancel")
    async def cancel_run(
        run_id: str,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        if run["state"] in {"completed", "failed", "cancelled", "rejected"}:
            return {"run_id": run_id, "state": run["state"], "reason_code": run["reason_code"]}

        await active_store.update_run(
            tenant_id=principal.tenant_id,
            run_id=run_id,
            state="cancelled",
            reason_code="cancelled_by_caller",
        )
        prior_events = await active_store.list_events(tenant_id=principal.tenant_id, run_id=run_id)
        trace_id = prior_events[-1]["trace_id"] if prior_events else "0" * 32
        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "run.finished",
            {
                "state": "cancelled",
                "reason_code": "cancelled_by_caller",
                "assessment_summary": None,
                "ticket_ids": run["ticket_ids"],
                "total_tokens": run["total_tokens"],
                "total_cost_inr": run["total_cost_inr"],
                "duration_ms": _elapsed_ms(run),
            },
        )
        return {"run_id": run_id, "state": "cancelled", "reason_code": "cancelled_by_caller"}

    @app.get("/v1/approvals/pending")
    async def list_pending_approvals(
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        pending = await active_store.list_pending_approvals(tenant_id=principal.tenant_id)
        return {"tenant_id": principal.tenant_id, "approvals": pending}

    @app.post("/v1/approvals/{approval_id}/decide")
    async def decide_approval(
        approval_id: str,
        body: ApprovalDecisionRequest,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        apr = await active_store.get_approval(tenant_id=principal.tenant_id, approval_id=approval_id)
        if apr is None:
            raise HTTPException(status_code=404, detail="Approval not found")
        if "dutybound:approve" not in principal.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Caller missing required 'dutybound:approve' scope",
            )
        if body.action_hash != apr["action_hash"]:
            raise HTTPException(status_code=400, detail="action_hash mismatch")
        if apr["status"] != "pending":
            return {"approval_id": approval_id, "status": apr["status"], "idempotent": True}

        run_id = apr["run_id"]
        run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        trace_id = apr["trace_id"]

        if body.decision == "rejected":
            await active_store.update_approval(
                tenant_id=principal.tenant_id,
                approval_id=approval_id,
                status="rejected",
                approver_sub=principal.subject,
                decision_reason=body.reason,
                receipt=None,
            )
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "approval.decided",
                {
                    "approval_id": approval_id,
                    "action_hash": apr["action_hash"],
                    "approver_sub": principal.subject,
                    "decision": "rejected",
                    "reason": body.reason,
                    "receipt_jti": None,
                },
            )
            await active_store.update_run(
                tenant_id=principal.tenant_id,
                run_id=run_id,
                state="rejected",
                reason_code="approval_rejected",
            )
            await _emit_event(
                principal.tenant_id,
                run_id,
                trace_id,
                "run.finished",
                {
                    "state": "rejected",
                    "reason_code": "approval_rejected",
                    "assessment_summary": None,
                    "ticket_ids": [],
                    "total_tokens": run["total_tokens"],
                    "total_cost_inr": run["total_cost_inr"],
                    "duration_ms": _elapsed_ms(run),
                },
            )
            return {"approval_id": approval_id, "state": "rejected", "reason_code": "approval_rejected"}

        receipt = signer.sign_receipt(
            approval_id=approval_id,
            action_hash=apr["action_hash"],
            approver_sub=principal.subject,
            tenant_id=principal.tenant_id,
        )
        await active_store.update_approval(
            tenant_id=principal.tenant_id,
            approval_id=approval_id,
            status="approved",
            approver_sub=principal.subject,
            decision_reason=body.reason,
            receipt=receipt,
        )

        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "run.resumed",
            {
                "from_checkpoint_id": run["checkpoint_id"],
                "worker_id": "worker-local-01",
                "lease_epoch": run["lease_epoch"],
                "reason": "approval_granted",
            },
        )
        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "approval.decided",
            {
                "approval_id": approval_id,
                "action_hash": apr["action_hash"],
                "approver_sub": principal.subject,
                "decision": "approved",
                "reason": body.reason,
                "receipt_jti": receipt["receipt_jti"],
            },
        )

        idem_key = f"idem-{hashlib.sha256((approval_id + apr['action_hash']).encode('utf-8')).hexdigest()[:24]}"
        call_id = f"call-{uuid.uuid4().hex[:8]}"
        fields = apr["preview"]["fields"]
        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "tool_call.started",
            {
                "call_id": call_id,
                "server": "actions-mcp",
                "tool_name": apr["tool_name"],
                "redacted_args": {
                    "control_id": fields["control_id"],
                    "action_hash": apr["action_hash"],
                    "idempotency_key": idem_key,
                },
            },
        )
        t_tool = time.perf_counter()
        tool_out = await _execute_sandbox_tool(
            ToolExecRequest(
                tool_name=apr["tool_name"],
                tenant_id=principal.tenant_id,
                run_id=run_id,
                approval_id=approval_id,
                action_hash=apr["action_hash"],
                idempotency_key=idem_key,
                fields=fields,
            )
        )
        ticket_ids = [*list(run["ticket_ids"]), str(tool_out["ticket_id"])]
        result_summary = f"ticket_id={tool_out['ticket_id']} replayed={tool_out['replayed']}"
        await active_store.record_action_ledger(
            idempotency_key=idem_key,
            tenant_id=principal.tenant_id,
            run_id=run_id,
            approval_id=approval_id,
            action_hash=apr["action_hash"],
            tool_name=apr["tool_name"],
            ticket_id=str(tool_out["ticket_id"]),
            result_summary=result_summary,
        )
        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "tool_call.finished",
            {
                "call_id": call_id,
                "server": "actions-mcp",
                "tool_name": apr["tool_name"],
                "redacted_args": {"control_id": fields["control_id"]},
                "result_summary": result_summary,
                "duration_ms": round((time.perf_counter() - t_tool) * 1000.0, 2),
                "status": "ok",
                "idempotency_key": idem_key,
                "approval_id": approval_id,
            },
        )

        assessment_summary = {"circular_ref": run["circular_ref"], "control_id": fields["control_id"]}
        await active_store.update_run(
            tenant_id=principal.tenant_id,
            run_id=run_id,
            state="completed",
            assessment_summary=assessment_summary,
            ticket_ids=ticket_ids,
        )
        await _emit_event(
            principal.tenant_id,
            run_id,
            trace_id,
            "run.finished",
            {
                "state": "completed",
                "reason_code": None,
                "assessment_summary": assessment_summary,
                "ticket_ids": ticket_ids,
                "total_tokens": run["total_tokens"],
                "total_cost_inr": run["total_cost_inr"],
                "duration_ms": _elapsed_ms(run),
            },
        )
        return {
            "approval_id": approval_id,
            "state": "completed",
            "ticket_ids": ticket_ids,
            "receipt_jti": receipt["receipt_jti"],
            "receipt_verified": signer.verify_receipt(receipt),
        }

    @app.post("/a2a")
    async def a2a_endpoint(
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        rpc = await request.json()
        req_id = rpc.get("id")
        method = rpc.get("method", "")
        params = rpc.get("params") or {}
        if method in {"tasks/get", "getTask"}:
            run_id = str(params.get("id", ""))
            run = await active_store.get_run(tenant_id=principal.tenant_id, run_id=run_id)
            if run is None:
                raise HTTPException(status_code=404, detail="Task not found")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "id": run_id,
                    "status": {
                        "state": map_run_state_to_a2a(
                            run["state"],
                            needs_bu_clarification=bool(run.get("needs_bu_clarification", False)),
                        )
                    },
                },
            }
        raise HTTPException(status_code=400, detail=f"Unsupported A2A method: {method}")

    return app


app = create_dutybound_app()
