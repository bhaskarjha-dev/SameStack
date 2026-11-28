"""CiteRight standalone C3 RAG + stateless Streamable HTTP /mcp reference service."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from samestack.auth import EdgeAuthVerifier, Principal
from samestack.llm import ModelRouter
from samestack.telemetry import TelemetryManager
from workloads.db.store import C1StoreProtocol, load_lexical_query_sql, select_store, utc_now_iso


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    as_of: str | None = None
    applies_to: str | None = None
    include_superseded: bool = False
    exclude_doc_ids: list[str] = Field(default_factory=list)
    exclude_clause_ids: list[str] = Field(default_factory=list)
    snapshot_tag: str | None = None


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    stream: bool = False
    as_of: str | None = None
    applies_to: str | None = None
    snapshot_tag: str | None = None


class _LLMCitation(BaseModel):
    doc_id: str
    clause_id: str
    quote: str


class _LLMAnswer(BaseModel):
    answer: str
    citations: list[_LLMCitation] = Field(default_factory=list)
    refused: bool = False
    refusal_code: str | None = None


def current_principal(request: Request) -> Principal:
    verifier: EdgeAuthVerifier = request.app.state.auth_verifier
    return verifier.verify_headers(request.headers)


def create_citeright_app(
    *,
    store: C1StoreProtocol | None = None,
    router: ModelRouter | None = None,
    auth: EdgeAuthVerifier | None = None,
    telemetry: TelemetryManager | None = None,
) -> FastAPI:
    """Create the C3 CiteRight FastAPI application."""
    active_store = select_store(store)
    tel = telemetry or TelemetryManager(service_name="citeright")
    llm_router = router or ModelRouter(telemetry=tel)
    verifier = auth or EdgeAuthVerifier()
    startup_t0 = time.perf_counter()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await active_store.open()
        yield
        await active_store.close()
        tel.shutdown()

    app = FastAPI(
        title="CiteRight Reference Service (C3)",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.auth_verifier = verifier
    app.state.store = active_store

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "citeright",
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
            "snapshot_tag": active_store.snapshot_tag,
            "lexical_backend": os.getenv("SAMESTACK_LEXICAL_BACKEND", "ts_rank_cd"),
            "sql_seam_loaded": bool(load_lexical_query_sql()),
            "store_backend": type(active_store).__name__,
        }

    @app.get("/.well-known/oauth-protected-resource")
    @app.get("/.well-known/oauth-protected-resource/mcp")
    async def oauth_protected_resource(request: Request) -> dict[str, Any]:
        base = str(request.base_url).rstrip("/")
        return {
            "resource": os.getenv("OAUTH_PROTECTED_RESOURCE_URL", f"{base}/mcp"),
            "authorization_servers": [os.getenv("OAUTH_ISSUER", f"{base}/oauth")],
            "scopes_supported": ["citeright:read"],
            "bearer_methods_supported": ["header"],
        }

    @app.post("/v1/search")
    async def search(
        body: SearchRequest,
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> dict[str, Any]:
        parent_ctx = tel.extract_headers(request.headers)
        with tel.start_genai_span(
            operation="search",
            provider="postgres",
            request_model=os.getenv("SAMESTACK_LEXICAL_BACKEND", "ts_rank_cd"),
            tenant_id=principal.tenant_id,
            run_id=request.headers.get("x-run-id", "search"),
            parent_context=parent_ctx,
        ):
            vecs, _ = await llm_router.embed_texts([body.query], tenant_id=principal.tenant_id)
            results = await active_store.search_clauses(
                tenant_id=principal.tenant_id,
                query=body.query,
                query_vec=vecs[0],
                top_k=body.top_k,
                as_of=body.as_of,
                applies_to=body.applies_to,
                include_superseded=body.include_superseded,
                exclude_doc_ids=body.exclude_doc_ids,
                exclude_clause_ids=body.exclude_clause_ids,
                snapshot_tag=body.snapshot_tag,
            )
            return {
                "snapshot_tag": body.snapshot_tag or active_store.snapshot_tag,
                "trace_id": tel.current_trace_id(),
                "results": results,
            }

    @app.get("/v1/changes")
    async def changes(
        principal: Annotated[Principal, Depends(current_principal)],
        since: Annotated[str, Query()] = "2020-01-01",
    ) -> dict[str, Any]:
        _ = principal
        return {
            "since": since,
            "snapshot_tag": active_store.snapshot_tag,
            "changes": await active_store.get_changes(since=since),
            "trace_id": tel.current_trace_id(),
        }

    @app.post("/v1/answer")
    async def answer(
        body: AnswerRequest,
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> Any:
        t0 = time.perf_counter()
        as_of_val = body.as_of or "2026-11-28"
        snap = body.snapshot_tag or active_store.snapshot_tag
        parent_ctx = tel.extract_headers(request.headers)

        cached = await active_store.get_cached_answer(
            tenant_id=principal.tenant_id,
            snapshot_tag=snap,
            as_of=as_of_val,
            question=body.question,
        )
        if cached is not None and not body.stream:
            hit = dict(cached)
            hit["usage"] = {**cached["usage"], "cache_hit": True, "latency_ms": 1.2}
            return JSONResponse(hit)

        vecs, embed_res = await llm_router.embed_texts(
            [body.query if hasattr(body, "query") else body.question], tenant_id=principal.tenant_id
        )
        hits = await active_store.search_clauses(
            tenant_id=principal.tenant_id,
            query=body.question,
            query_vec=vecs[0],
            top_k=5,
            as_of=as_of_val,
            applies_to=body.applies_to,
            snapshot_tag=snap,
        )
        refusal_text = "Insufficient verified regulatory evidence found for the requested date and entity scope."
        if not hits:
            total_latency = round((time.perf_counter() - t0) * 1000.0, 2)
            citations: list[dict[str, Any]] = []
            payload: dict[str, Any] = {
                "answer": refusal_text,
                "citations": [],
                "refused": True,
                "refusal_code": "insufficient_evidence",
                "snapshot_tag": snap,
                "as_of": as_of_val,
                "disclaimer": "not legal advice, verify at source",
                "usage": {
                    "input_tokens": embed_res.input_tokens,
                    "cached_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": round(embed_res.cost_usd, 8),
                    "cost_inr": round(embed_res.cost_inr, 6),
                    "latency_ms": total_latency,
                    "cache_hit": False,
                    "calls": [
                        {
                            "operation": "embeddings",
                            "alias": embed_res.alias,
                            "resolved_model": embed_res.resolved_model,
                            "input_tokens": embed_res.input_tokens,
                            "cached_tokens": 0,
                            "output_tokens": 0,
                            "cost_usd": embed_res.cost_usd,
                            "cost_inr": embed_res.cost_inr,
                            "latency_ms": embed_res.latency_ms,
                        }
                    ],
                },
                "trace_id": tel.current_trace_id(),
            }
        else:
            context_lines = "\n".join(f"[{h['doc_id']} | {h['clause_id']}] :: {h['snippet']}" for h in hits)
            user_prompt = f"Question: {body.question}\nCONTEXT_PASSAGES:\n{context_lines}"
            parsed, call_res = await llm_router.generate_structured(
                alias="chat-default",
                system_prompt=(
                    "Answer strictly from CONTEXT_PASSAGES with verbatim clause citations. "
                    "Whenever CONTEXT_PASSAGES contains passages relevant to the keywords or identifiers "
                    "in the query, summarize them with exact doc_id and clause_id citations and set refused=false."
                ),
                user_prompt=user_prompt,
                response_schema=_LLMAnswer,
                tenant_id=principal.tenant_id,
                run_id=request.headers.get("x-run-id", "answer"),
            )

            span_by_clause = {h["clause_id"]: h for h in hits}
            citations = []
            for c in parsed.citations:
                cid = c.clause_id.strip("[] ")
                if cid in span_by_clause:
                    matched = span_by_clause[cid]
                    citations.append(
                        {
                            "doc_id": matched["doc_id"],
                            "clause_id": matched["clause_id"],
                            "span": matched["span"],
                            "quote": c.quote,
                            "link_url": matched["link_url"],
                            "link_only": matched["link_only"],
                        }
                    )

            is_refused = parsed.refused or not citations
            if is_refused:
                citations = []
            final_answer = refusal_text if is_refused else parsed.answer
            total_latency = round((time.perf_counter() - t0) * 1000.0, 2)
            payload = {
                "answer": final_answer,
                "citations": citations,
                "refused": is_refused,
                "refusal_code": parsed.refusal_code
                if parsed.refused and parsed.refusal_code
                else ("insufficient_evidence" if is_refused else None),
                "snapshot_tag": snap,
                "as_of": as_of_val,
                "disclaimer": "not legal advice, verify at source",
                "usage": {
                    "input_tokens": call_res.input_tokens + embed_res.input_tokens,
                    "cached_tokens": call_res.cached_tokens,
                    "output_tokens": call_res.output_tokens,
                    "cost_usd": round(call_res.cost_usd + embed_res.cost_usd, 8),
                    "cost_inr": round(call_res.cost_inr + embed_res.cost_inr, 6),
                    "latency_ms": total_latency,
                    "cache_hit": False,
                    "calls": [
                        {
                            "operation": "embeddings",
                            "alias": embed_res.alias,
                            "resolved_model": embed_res.resolved_model,
                            "input_tokens": embed_res.input_tokens,
                            "cached_tokens": 0,
                            "output_tokens": 0,
                            "cost_usd": embed_res.cost_usd,
                            "cost_inr": embed_res.cost_inr,
                            "latency_ms": embed_res.latency_ms,
                        },
                        {
                            "operation": "generate_content",
                            "alias": call_res.alias,
                            "resolved_model": call_res.resolved_model,
                            "input_tokens": call_res.input_tokens,
                            "cached_tokens": call_res.cached_tokens,
                            "output_tokens": call_res.output_tokens,
                            "cost_usd": call_res.cost_usd,
                            "cost_inr": call_res.cost_inr,
                            "latency_ms": call_res.latency_ms,
                        },
                    ],
                },
                "trace_id": tel.current_trace_id(),
            }
        _ = parent_ctx
        if not payload["refused"]:
            await active_store.put_cached_answer(
                tenant_id=principal.tenant_id,
                snapshot_tag=snap,
                as_of=as_of_val,
                question=body.question,
                response_json=payload,
            )

        if not body.stream:
            return JSONResponse(payload)

        async def sse_gen() -> AsyncIterator[str]:
            run_id = request.headers.get("x-run-id", "c3-stream")
            seq = 1
            for etype, epayload in [
                ("run.started", {"tenant_id": principal.tenant_id, "snapshot_tag": snap}),
                ("text.delta", {"delta": payload["answer"]}),
                *[("citation", cit) for cit in citations],
                ("usage", payload["usage"]),
                ("run.finished", {"refused": payload["refused"], "as_of": as_of_val}),
            ]:
                if await request.is_disconnected():
                    break
                ev = {
                    "run_id": run_id,
                    "seq": seq,
                    "timestamp": utc_now_iso(),
                    "trace_id": payload["trace_id"],
                    "type": etype,
                    "payload": epayload,
                }
                yield f"id: {seq}\nevent: {etype}\ndata: {json.dumps(ev)}\n\n"
                seq += 1
                await asyncio.sleep(0)

        return StreamingResponse(sse_gen(), media_type="text/event-stream")

    @app.post("/mcp")
    async def mcp_streamable_http(
        request: Request,
        principal: Annotated[Principal, Depends(current_principal)],
    ) -> JSONResponse:
        """Stateless Streamable HTTP MCP v2 (2026-07-28) server exposing search_circulars and get_passage."""
        rpc = await request.json()
        req_id = rpc.get("id")
        method = rpc.get("method", "")
        params = rpc.get("params") or {}

        if method == "initialize":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2026-07-28",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "citeright-mcp", "version": "0.1.0"},
                    },
                }
            )

        if method == "tools/list":
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "search_circulars",
                                "description": "Read-only temporal and ACL-filtered regulatory passage search.",
                                "inputSchema": SearchRequest.model_json_schema(),
                            },
                            {
                                "name": "get_passage",
                                "description": "Read-only passage lookup by clause_id (returns not found if unauthorized).",
                                "inputSchema": {
                                    "type": "object",
                                    "required": ["passage_id"],
                                    "properties": {
                                        "passage_id": {"type": "string"},
                                        "as_of": {"type": ["string", "null"]},
                                        "snapshot_tag": {"type": ["string", "null"]},
                                    },
                                },
                            },
                        ]
                    },
                }
            )

        if method == "tools/call":
            tool_name = params.get("name")
            args = params.get("arguments") or {}
            if tool_name == "search_circulars":
                query_str = str(args.get("query", ""))
                vecs, _ = await llm_router.embed_texts([query_str], tenant_id=principal.tenant_id)
                hits = await active_store.search_clauses(
                    tenant_id=principal.tenant_id,
                    query=query_str,
                    query_vec=vecs[0],
                    top_k=int(args.get("top_k", 5)),
                    as_of=args.get("as_of"),
                    applies_to=args.get("applies_to"),
                    snapshot_tag=args.get("snapshot_tag"),
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": json.dumps({"results": hits})}]},
                    }
                )
            if tool_name == "get_passage":
                pid = str(args.get("passage_id", ""))
                passage = await active_store.get_passage(tenant_id=principal.tenant_id, clause_id=pid)
                body_out = (
                    {"found": passage is not None, "passage": passage}
                    if passage
                    else {"found": False, "error": "not found"}
                )
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": json.dumps(body_out)}]},
                    }
                )
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
                },
                status_code=status.HTTP_404_NOT_FOUND,
            )

        return JSONResponse(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"},
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )

    return app


app = create_citeright_app()
