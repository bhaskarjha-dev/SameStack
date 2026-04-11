"""Dual-backend storage layer: PostgreSQL 17+ FORCE RLS or seeded deterministic in-memory store."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol, cast

from samestack.config import REPO_ROOT
from samestack.llm import _deterministic_embedding
from workloads.db.seed_c1 import SEED_DIR, build_c1_seed

MIGRATIONS_DIR = REPO_ROOT / "workloads/db/migrations"
QUERIES_DIR = REPO_ROOT / "workloads/db/queries"


class C1StoreProtocol(Protocol):
    """Unified async storage contract implemented by InMemoryC1Store and PostgresC1Store."""

    snapshot_tag: str

    async def open(self) -> None: ...

    async def close(self) -> None: ...

    async def ping(self) -> bool: ...

    async def search_clauses(
        self,
        *,
        tenant_id: str,
        query: str,
        query_vec: list[float],
        top_k: int = 5,
        as_of: str | None = None,
        applies_to: str | None = None,
        include_superseded: bool = False,
        exclude_doc_ids: list[str] | None = None,
        exclude_clause_ids: list[str] | None = None,
        snapshot_tag: str | None = None,
    ) -> list[dict[str, Any]]: ...

    async def get_passage(self, *, tenant_id: str, clause_id: str) -> dict[str, Any] | None: ...

    async def get_changes(self, *, since: str) -> list[dict[str, Any]]: ...

    async def get_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
    ) -> dict[str, Any] | None: ...

    async def put_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
        response_json: dict[str, Any],
    ) -> None: ...

    async def get_controls(self, *, tenant_id: str) -> list[dict[str, Any]]: ...

    async def create_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        initiator_sub: str,
        state: str,
        snapshot_tag: str,
        circular_ref: str,
        checkpoint_id: str,
        needs_bu_clarification: bool = False,
    ) -> dict[str, Any]: ...

    async def get_run(self, *, tenant_id: str, run_id: str) -> dict[str, Any] | None: ...

    async def update_run(
        self,
        *,
        tenant_id: str,
        run_id: str,
        state: str | None = None,
        reason_code: str | None = None,
        assessment_summary: dict[str, Any] | None = None,
        ticket_ids: list[str] | None = None,
        total_tokens: int | None = None,
        total_cost_inr: float | None = None,
    ) -> None: ...

    async def emit_event(
        self,
        *,
        tenant_id: str,
        run_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def list_events(self, *, tenant_id: str, run_id: str, after: int = 0) -> list[dict[str, Any]]: ...

    async def create_approval(
        self,
        *,
        approval_id: str,
        run_id: str,
        tenant_id: str,
        action_hash: str,
        tool_name: str,
        preview: dict[str, Any],
        risk: str,
        status: str,
        trace_id: str,
        expires_at: str,
    ) -> dict[str, Any]: ...

    async def get_approval(self, *, tenant_id: str, approval_id: str) -> dict[str, Any] | None: ...

    async def update_approval(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        status: str,
        approver_sub: str,
        decision_reason: str,
        receipt: dict[str, Any] | None = None,
    ) -> None: ...

    async def list_pending_approvals(self, *, tenant_id: str) -> list[dict[str, Any]]: ...

    async def record_action_ledger(
        self,
        *,
        idempotency_key: str,
        tenant_id: str,
        run_id: str,
        approval_id: str,
        action_hash: str,
        tool_name: str,
        ticket_id: str,
        result_summary: str,
    ) -> None: ...


@dataclass(slots=True)
class InMemoryC1Store:
    """Thread-safe/async deterministic store mirroring PostgreSQL 17+ FORCE RLS and RRF behavior."""

    documents: dict[str, dict[str, Any]] = field(default_factory=dict)
    lineage: list[dict[str, Any]] = field(default_factory=list)
    clauses: dict[str, dict[str, Any]] = field(default_factory=dict)
    controls: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    cache: dict[tuple[str, str, str, str], dict[str, Any]] = field(default_factory=dict)
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    approvals: dict[str, dict[str, Any]] = field(default_factory=dict)
    action_ledger: dict[str, dict[str, Any]] = field(default_factory=dict)
    snapshot_tag: str = "corpus-fixture-v2"

    def seed_from_c1(self, seed_dir: Path = SEED_DIR) -> None:
        if not (seed_dir / "manifest.json").exists():
            build_c1_seed(seed_dir)
        manifest = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
        self.snapshot_tag = manifest["snapshot_tag"]
        self.documents = {d["doc_id"]: d for d in manifest["documents"]}
        self.lineage = list(manifest["lineage"])
        self.clauses = {}
        for line in (seed_dir / "clauses.jsonl").read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            item["embedding"] = _deterministic_embedding(item["text_body"], 768)
            self.clauses[item["clause_id"]] = item
        for t in manifest["tenants"]:
            tid = t["tenant_id"]
            cpath = seed_dir / "tenants" / tid / "controls.json"
            self.controls[tid] = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else []

    async def open(self) -> None:
        if not self.clauses:
            self.seed_from_c1()

    async def close(self) -> None:
        return None

    async def ping(self) -> bool:
        return bool(self.clauses)

    async def search_clauses(
        self,
        *,
        tenant_id: str,
        query: str,
        query_vec: list[float],
        top_k: int = 5,
        as_of: str | None = None,
        applies_to: str | None = None,
        include_superseded: bool = False,
        exclude_doc_ids: list[str] | None = None,
        exclude_clause_ids: list[str] | None = None,
        snapshot_tag: str | None = None,
    ) -> list[dict[str, Any]]:
        if not tenant_id:
            return []
        target_date = date.fromisoformat(as_of) if as_of else date(2026, 11, 28)
        ex_docs = set(exclude_doc_ids or [])
        ex_clauses = set(exclude_clause_ids or [])
        _ = snapshot_tag

        eligible: list[dict[str, Any]] = []
        for c in self.clauses.values():
            if c["tenant_id"] not in ("public", tenant_id):
                continue
            if c["doc_id"] in ex_docs or c["clause_id"] in ex_clauses:
                continue
            eff = date.fromisoformat(c["effective_from"])
            if eff > target_date:
                continue
            if not include_superseded and c.get("superseded_on"):
                sup = date.fromisoformat(c["superseded_on"])
                if sup <= target_date:
                    continue
            if applies_to and applies_to not in c["applies_to"]:
                continue
            eligible.append(c)

        q_tokens = set(re.findall(r"[a-z0-9_]+", query.lower()))
        lex_scores: list[tuple[str, float]] = []
        vec_scores: list[tuple[str, float]] = []
        for c in eligible:
            doc_tokens = set(re.findall(r"[a-z0-9_]+", (c["title"] + " " + c["text_body"]).lower()))
            overlap = len(q_tokens & doc_tokens)
            if overlap > 0:
                lex_scores.append((c["clause_id"], overlap / max(1, len(q_tokens))))
            emb = c["embedding"]
            cos = sum(a * b for a, b in zip(query_vec, emb, strict=True))
            if cos > 0.15:
                vec_scores.append((c["clause_id"], cos))

        lex_rank = {cid: idx + 1 for idx, (cid, _) in enumerate(sorted(lex_scores, key=lambda x: (-x[1], x[0])))}
        vec_rank = {cid: idx + 1 for idx, (cid, _) in enumerate(sorted(vec_scores, key=lambda x: (-x[1], x[0])))}

        ranked: list[tuple[float, dict[str, Any]]] = []
        for c in eligible:
            cid = c["clause_id"]
            if cid not in lex_rank and cid not in vec_rank:
                continue
            score = (1.0 / (60.0 + lex_rank[cid]) if cid in lex_rank else 0.0) + (
                1.0 / (60.0 + vec_rank[cid]) if cid in vec_rank else 0.0
            )
            doc = self.documents[c["doc_id"]]
            ranked.append(
                (
                    score,
                    {
                        "doc_id": c["doc_id"],
                        "clause_id": cid,
                        "version": c["version"],
                        "applies_to": c["applies_to"],
                        "span": {
                            "page_start": c["page_start"],
                            "page_end": c["page_end"],
                            "char_start": 0,
                            "char_end": len(c["text_body"]),
                        },
                        "score": round(score, 6),
                        "snippet": c["text_body"],
                        "link_url": doc["source_url"],
                        "link_only": bool(doc.get("link_only", False)),
                    },
                )
            )
        ranked.sort(key=lambda item: (-item[0], item[1]["clause_id"]))
        return [item[1] for item in ranked[:top_k]]

    async def get_passage(self, *, tenant_id: str, clause_id: str) -> dict[str, Any] | None:
        if not tenant_id:
            return None
        c = self.clauses.get(clause_id)
        if c is None or c["tenant_id"] not in ("public", tenant_id):
            return None
        doc = self.documents[c["doc_id"]]
        return {
            "doc_id": c["doc_id"],
            "clause_id": c["clause_id"],
            "version": c["version"],
            "applies_to": c["applies_to"],
            "text_body": c["text_body"],
            "span": {
                "page_start": c["page_start"],
                "page_end": c["page_end"],
                "char_start": 0,
                "char_end": len(c["text_body"]),
            },
            "link_url": doc["source_url"],
            "link_only": bool(doc.get("link_only", False)),
        }

    async def get_changes(self, *, since: str) -> list[dict[str, Any]]:
        since_date = "2000-01-01" if since.startswith("corpus-") else since
        return [
            {
                "source_doc_id": ln["source_doc_id"],
                "target_doc_id": ln["target_doc_id"],
                "relation_type": ln["relation_type"],
                "effective_from": ln["effective_from"],
                "affected_clauses": ln["affected_clauses"],
                "evidence_note": ln["evidence_note"],
                "snapshot_tag": self.snapshot_tag,
            }
            for ln in self.lineage
            if ln["effective_from"] >= since_date
        ]

    async def get_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
    ) -> dict[str, Any] | None:
        key = (tenant_id, snapshot_tag, as_of, hashlib.sha256(question.encode("utf-8")).hexdigest())
        return self.cache.get(key)

    async def put_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
        response_json: dict[str, Any],
    ) -> None:
        key = (tenant_id, snapshot_tag, as_of, hashlib.sha256(question.encode("utf-8")).hexdigest())
        self.cache[key] = response_json

    async def get_controls(self, *, tenant_id: str) -> list[dict[str, Any]]:
        return list(self.controls.get(tenant_id, []))

    async def create_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        initiator_sub: str,
        state: str,
        snapshot_tag: str,
        circular_ref: str,
        checkpoint_id: str,
        needs_bu_clarification: bool = False,
    ) -> dict[str, Any]:
        run_obj = {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "initiator_sub": initiator_sub,
            "state": state,
            "reason_code": None,
            "snapshot_tag": snapshot_tag,
            "circular_ref": circular_ref,
            "checkpoint_id": checkpoint_id,
            "lease_epoch": 1,
            "needs_bu_clarification": needs_bu_clarification,
            "assessment_summary": None,
            "ticket_ids": [],
            "total_tokens": 0,
            "total_cost_inr": 0.0,
            "created_at": datetime.now(UTC).isoformat(),
        }
        self.runs[run_id] = run_obj
        return dict(run_obj)

    async def get_run(self, *, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        run = self.runs.get(run_id)
        if run is None or run["tenant_id"] != tenant_id:
            return None
        return dict(run)

    async def update_run(
        self,
        *,
        tenant_id: str,
        run_id: str,
        state: str | None = None,
        reason_code: str | None = None,
        assessment_summary: dict[str, Any] | None = None,
        ticket_ids: list[str] | None = None,
        total_tokens: int | None = None,
        total_cost_inr: float | None = None,
    ) -> None:
        run = self.runs.get(run_id)
        if run is None or run["tenant_id"] != tenant_id:
            return
        if state is not None:
            run["state"] = state
        if reason_code is not None:
            run["reason_code"] = reason_code
        if assessment_summary is not None:
            run["assessment_summary"] = assessment_summary
        if ticket_ids is not None:
            run["ticket_ids"] = list(ticket_ids)
        if total_tokens is not None:
            run["total_tokens"] = total_tokens
        if total_cost_inr is not None:
            run["total_cost_inr"] = total_cost_inr

    async def emit_event(
        self,
        *,
        tenant_id: str,
        run_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        _ = tenant_id
        ev_list = self.events.setdefault(run_id, [])
        ev = {
            "run_id": run_id,
            "seq": len(ev_list) + 1,
            "timestamp": utc_now_iso(),
            "trace_id": trace_id,
            "type": event_type,
            "payload": payload,
        }
        ev_list.append(ev)
        return ev

    async def list_events(self, *, tenant_id: str, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        run = self.runs.get(run_id)
        if run is None or run["tenant_id"] != tenant_id:
            return []
        return [dict(e) for e in self.events.get(run_id, []) if e["seq"] > after]

    async def create_approval(
        self,
        *,
        approval_id: str,
        run_id: str,
        tenant_id: str,
        action_hash: str,
        tool_name: str,
        preview: dict[str, Any],
        risk: str,
        status: str,
        trace_id: str,
        expires_at: str,
    ) -> dict[str, Any]:
        apr = {
            "approval_id": approval_id,
            "run_id": run_id,
            "tenant_id": tenant_id,
            "action_hash": action_hash,
            "tool_name": tool_name,
            "preview": preview,
            "risk": risk,
            "status": status,
            "trace_id": trace_id,
            "expires_at": expires_at,
        }
        self.approvals[approval_id] = apr
        return dict(apr)

    async def get_approval(self, *, tenant_id: str, approval_id: str) -> dict[str, Any] | None:
        apr = self.approvals.get(approval_id)
        if apr is None or apr["tenant_id"] != tenant_id:
            return None
        return dict(apr)

    async def update_approval(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        status: str,
        approver_sub: str,
        decision_reason: str,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        apr = self.approvals.get(approval_id)
        if apr is None or apr["tenant_id"] != tenant_id:
            return
        apr["status"] = status
        apr["approver_sub"] = approver_sub
        apr["decision_reason"] = decision_reason
        if receipt is not None:
            apr["receipt_jti"] = receipt.get("receipt_jti")
            apr["receipt"] = receipt

    async def list_pending_approvals(self, *, tenant_id: str) -> list[dict[str, Any]]:
        return [
            {k: v for k, v in a.items() if k != "trace_id"}
            for a in self.approvals.values()
            if a["tenant_id"] == tenant_id and a["status"] == "pending"
        ]

    async def record_action_ledger(
        self,
        *,
        idempotency_key: str,
        tenant_id: str,
        run_id: str,
        approval_id: str,
        action_hash: str,
        tool_name: str,
        ticket_id: str,
        result_summary: str,
    ) -> None:
        self.action_ledger.setdefault(
            idempotency_key,
            {
                "idempotency_key": idempotency_key,
                "tenant_id": tenant_id,
                "run_id": run_id,
                "approval_id": approval_id,
                "action_hash": action_hash,
                "tool_name": tool_name,
                "ticket_id": ticket_id,
                "result_summary": result_summary,
            },
        )


@dataclass(slots=True)
class PostgresC1Store:
    """Async PostgreSQL 17+ storage backend enforcing transaction-local FORCE RLS via app.tenant_id."""

    database_url: str
    snapshot_tag: str = "corpus-fixture-v2"
    _pool: Any = field(default=None, init=False, repr=False)
    _lock: asyncio.Lock | None = field(default=None, init=False, repr=False)

    async def _ensure_pool(self) -> Any:
        if self._pool is not None:
            return self._pool
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._pool is None:
                from psycopg_pool import AsyncConnectionPool

                pool = AsyncConnectionPool(
                    conninfo=self.database_url,
                    min_size=1,
                    max_size=10,
                    open=False,
                )
                await pool.open()
                self._pool = pool
        return self._pool

    async def open(self) -> None:
        await self._ensure_pool()

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def ping(self) -> bool:
        pool = await self._ensure_pool()
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT 1")
            row = await cur.fetchone()
            return bool(row and row[0] == 1)

    async def search_clauses(
        self,
        *,
        tenant_id: str,
        query: str,
        query_vec: list[float],
        top_k: int = 5,
        as_of: str | None = None,
        applies_to: str | None = None,
        include_superseded: bool = False,
        exclude_doc_ids: list[str] | None = None,
        exclude_clause_ids: list[str] | None = None,
        snapshot_tag: str | None = None,
    ) -> list[dict[str, Any]]:
        if not tenant_id:
            return []
        from psycopg import sql as pg_sql

        target_date = date.fromisoformat(as_of) if as_of else date(2026, 11, 28)
        vec_str = "[" + ",".join(f"{v:.6f}" for v in query_vec) + "]"
        sql_text = load_lexical_query_sql()
        pool = await self._ensure_pool()

        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                pg_sql.SQL(cast(Any, sql_text)),
                {
                    "snapshot_tag": snapshot_tag or self.snapshot_tag,
                    "as_of": target_date,
                    "include_superseded": bool(include_superseded),
                    "applies_to": applies_to,
                    "exclude_doc_ids": list(exclude_doc_ids or []),
                    "exclude_clause_ids": list(exclude_clause_ids or []),
                    "query": query,
                    "query_vec": vec_str,
                    "candidate_k": max(20, top_k * 4),
                    "top_k": top_k,
                },
            )
            rows = await cur.fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            ver = r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2])
            results.append(
                {
                    "doc_id": str(r[1]),
                    "clause_id": str(r[0]),
                    "version": ver,
                    "applies_to": list(r[3]),
                    "span": {
                        "page_start": int(r[4]),
                        "page_end": int(r[5]),
                        "char_start": int(r[6]),
                        "char_end": int(r[7]),
                    },
                    "score": round(float(r[11]), 6),
                    "snippet": str(r[8]),
                    "link_url": str(r[9]),
                    "link_only": bool(r[10]),
                }
            )
        return results

    async def get_passage(self, *, tenant_id: str, clause_id: str) -> dict[str, Any] | None:
        if not tenant_id:
            return None
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                SELECT
                    c.doc_id,
                    c.clause_id,
                    c.version,
                    c.applies_to,
                    c.text_body,
                    c.page_start,
                    c.page_end,
                    c.char_start,
                    c.char_end,
                    d.source_url,
                    d.link_only
                FROM clauses c
                JOIN documents d ON d.doc_id = c.doc_id
                WHERE c.clause_id = %s
                """,
                (clause_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        ver = row[2].isoformat() if hasattr(row[2], "isoformat") else str(row[2])
        return {
            "doc_id": str(row[0]),
            "clause_id": str(row[1]),
            "version": ver,
            "applies_to": list(row[3]),
            "text_body": str(row[4]),
            "span": {
                "page_start": int(row[5]),
                "page_end": int(row[6]),
                "char_start": int(row[7]),
                "char_end": int(row[8]),
            },
            "link_url": str(row[9]),
            "link_only": bool(row[10]),
        }

    async def get_changes(self, *, since: str) -> list[dict[str, Any]]:
        since_date = date(2000, 1, 1) if since.startswith("corpus-") else date.fromisoformat(since)
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            cur = await conn.execute(
                """
                SELECT source_doc_id, target_doc_id, relation_type, effective_from, affected_clauses, evidence_note
                FROM document_lineage
                WHERE effective_from >= %s
                ORDER BY effective_from ASC, id ASC
                """,
                (since_date,),
            )
            rows = await cur.fetchall()
        return [
            {
                "source_doc_id": str(r[0]),
                "target_doc_id": str(r[1]),
                "relation_type": str(r[2]),
                "effective_from": r[3].isoformat() if hasattr(r[3], "isoformat") else str(r[3]),
                "affected_clauses": list(r[4]),
                "evidence_note": str(r[5]),
                "snapshot_tag": self.snapshot_tag,
            }
            for r in rows
        ]

    @staticmethod
    def _cache_identity(tenant_id: str, snapshot_tag: str, as_of: str, question: str) -> tuple[str, date, str]:
        q_sha = hashlib.sha256(question.encode("utf-8")).hexdigest()
        as_of_d = date.fromisoformat(as_of)
        cache_key = f"{tenant_id}:{snapshot_tag}:{as_of}:{q_sha}"
        return cache_key, as_of_d, q_sha

    async def get_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
    ) -> dict[str, Any] | None:
        cache_key, _as_of_d, _q_sha = self._cache_identity(tenant_id, snapshot_tag, as_of, question)
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                "SELECT response_json FROM exact_answer_cache WHERE cache_key = %s",
                (cache_key,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        val = row[0]
        return dict(val) if isinstance(val, dict) else dict(json.loads(str(val)))

    async def put_cached_answer(
        self,
        *,
        tenant_id: str,
        snapshot_tag: str,
        as_of: str,
        question: str,
        response_json: dict[str, Any],
    ) -> None:
        from psycopg.types.json import Jsonb

        cache_key, as_of_d, q_sha = self._cache_identity(tenant_id, snapshot_tag, as_of, question)
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(
                """
                INSERT INTO exact_answer_cache (
                    cache_key, tenant_id, snapshot_tag, as_of_date, question_sha256, response_json
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (cache_key) DO UPDATE SET
                    response_json = EXCLUDED.response_json,
                    created_at = NOW()
                """,
                (cache_key, tenant_id, snapshot_tag, as_of_d, q_sha, Jsonb(response_json)),
            )

    async def get_controls(self, *, tenant_id: str) -> list[dict[str, Any]]:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                "SELECT payload FROM tenant_controls WHERE tenant_id = %s ORDER BY control_id ASC",
                (tenant_id,),
            )
            rows = await cur.fetchall()
        return [dict(r[0]) if isinstance(r[0], dict) else dict(json.loads(str(r[0]))) for r in rows]

    async def create_run(
        self,
        *,
        run_id: str,
        tenant_id: str,
        initiator_sub: str,
        state: str,
        snapshot_tag: str,
        circular_ref: str,
        checkpoint_id: str,
        needs_bu_clarification: bool = False,
    ) -> dict[str, Any]:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                INSERT INTO dutybound_runs (
                    run_id, tenant_id, initiator_sub, state, snapshot_tag,
                    circular_ref, checkpoint_id, needs_bu_clarification
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING created_at
                """,
                (
                    run_id,
                    tenant_id,
                    initiator_sub,
                    state,
                    snapshot_tag,
                    circular_ref,
                    checkpoint_id,
                    bool(needs_bu_clarification),
                ),
            )
            row = await cur.fetchone()
        created_at = row[0].isoformat() if row and hasattr(row[0], "isoformat") else utc_now_iso()
        return {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "initiator_sub": initiator_sub,
            "state": state,
            "reason_code": None,
            "snapshot_tag": snapshot_tag,
            "circular_ref": circular_ref,
            "checkpoint_id": checkpoint_id,
            "lease_epoch": 1,
            "needs_bu_clarification": bool(needs_bu_clarification),
            "assessment_summary": None,
            "ticket_ids": [],
            "total_tokens": 0,
            "total_cost_inr": 0.0,
            "created_at": created_at,
        }

    async def get_run(self, *, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                SELECT run_id, tenant_id, initiator_sub, state, reason_code, snapshot_tag,
                       circular_ref, checkpoint_id, lease_epoch, needs_bu_clarification,
                       assessment_summary, ticket_ids, total_tokens, total_cost_inr, created_at
                FROM dutybound_runs
                WHERE run_id = %s
                """,
                (run_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        return {
            "run_id": str(row[0]),
            "tenant_id": str(row[1]),
            "initiator_sub": str(row[2]),
            "state": str(row[3]),
            "reason_code": str(row[4]) if row[4] is not None else None,
            "snapshot_tag": str(row[5]),
            "circular_ref": str(row[6]),
            "checkpoint_id": str(row[7]),
            "lease_epoch": int(row[8]),
            "needs_bu_clarification": bool(row[9]),
            "assessment_summary": row[10],
            "ticket_ids": list(row[11] or []),
            "total_tokens": int(row[12]),
            "total_cost_inr": float(row[13]),
            "created_at": row[14].isoformat() if hasattr(row[14], "isoformat") else str(row[14]),
        }

    async def update_run(
        self,
        *,
        tenant_id: str,
        run_id: str,
        state: str | None = None,
        reason_code: str | None = None,
        assessment_summary: dict[str, Any] | None = None,
        ticket_ids: list[str] | None = None,
        total_tokens: int | None = None,
        total_cost_inr: float | None = None,
    ) -> None:
        from psycopg import sql as pg_sql
        from psycopg.types.json import Jsonb

        assignments: list[Any] = [pg_sql.SQL("updated_at = NOW()")]
        params: list[Any] = []
        if state is not None:
            assignments.append(pg_sql.SQL("state = %s"))
            params.append(state)
        if reason_code is not None:
            assignments.append(pg_sql.SQL("reason_code = %s"))
            params.append(reason_code)
        if assessment_summary is not None:
            assignments.append(pg_sql.SQL("assessment_summary = %s"))
            params.append(Jsonb(assessment_summary))
        if ticket_ids is not None:
            assignments.append(pg_sql.SQL("ticket_ids = %s"))
            params.append(list(ticket_ids))
        if total_tokens is not None:
            assignments.append(pg_sql.SQL("total_tokens = %s"))
            params.append(total_tokens)
        if total_cost_inr is not None:
            assignments.append(pg_sql.SQL("total_cost_inr = %s"))
            params.append(total_cost_inr)

        params.append(run_id)
        stmt = pg_sql.SQL("UPDATE dutybound_runs SET {} WHERE run_id = %s").format(
            pg_sql.SQL(", ").join(assignments)
        )
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(stmt, tuple(params))

    async def emit_event(
        self,
        *,
        tenant_id: str,
        run_id: str,
        trace_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute("SELECT run_id FROM dutybound_runs WHERE run_id = %s FOR UPDATE", (run_id,))
            cur = await conn.execute(
                """
                INSERT INTO dutybound_events (run_id, seq, tenant_id, trace_id, event_type, payload)
                VALUES (
                    %s,
                    (SELECT COALESCE(MAX(seq), 0) + 1 FROM dutybound_events WHERE run_id = %s),
                    %s, %s, %s, %s
                )
                RETURNING seq, event_ts
                """,
                (run_id, run_id, tenant_id, trace_id, event_type, Jsonb(payload)),
            )
            row = await cur.fetchone()
        assert row is not None
        ts = row[1].isoformat().replace("+00:00", "Z") if hasattr(row[1], "isoformat") else utc_now_iso()
        return {
            "run_id": run_id,
            "seq": int(row[0]),
            "timestamp": ts,
            "trace_id": trace_id,
            "type": event_type,
            "payload": payload,
        }

    async def list_events(self, *, tenant_id: str, run_id: str, after: int = 0) -> list[dict[str, Any]]:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                SELECT run_id, seq, event_ts, trace_id, event_type, payload
                FROM dutybound_events
                WHERE run_id = %s AND seq > %s
                ORDER BY seq ASC
                """,
                (run_id, after),
            )
            rows = await cur.fetchall()
        events: list[dict[str, Any]] = []
        for r in rows:
            ts = r[2].isoformat().replace("+00:00", "Z") if hasattr(r[2], "isoformat") else str(r[2])
            payload = dict(r[5]) if isinstance(r[5], dict) else dict(json.loads(str(r[5])))
            events.append(
                {
                    "run_id": str(r[0]),
                    "seq": int(r[1]),
                    "timestamp": ts,
                    "trace_id": str(r[3]),
                    "type": str(r[4]),
                    "payload": payload,
                }
            )
        return events

    async def create_approval(
        self,
        *,
        approval_id: str,
        run_id: str,
        tenant_id: str,
        action_hash: str,
        tool_name: str,
        preview: dict[str, Any],
        risk: str,
        status: str,
        trace_id: str,
        expires_at: str,
    ) -> dict[str, Any]:
        from psycopg.types.json import Jsonb

        exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(
                """
                INSERT INTO dutybound_approvals (
                    approval_id, run_id, tenant_id, action_hash, tool_name,
                    preview, risk, status, trace_id, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    approval_id,
                    run_id,
                    tenant_id,
                    action_hash,
                    tool_name,
                    Jsonb(preview),
                    risk,
                    status,
                    trace_id,
                    exp_dt,
                ),
            )
        return {
            "approval_id": approval_id,
            "run_id": run_id,
            "tenant_id": tenant_id,
            "action_hash": action_hash,
            "tool_name": tool_name,
            "preview": preview,
            "risk": risk,
            "status": status,
            "trace_id": trace_id,
            "expires_at": expires_at,
        }

    async def get_approval(self, *, tenant_id: str, approval_id: str) -> dict[str, Any] | None:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                SELECT approval_id, run_id, tenant_id, action_hash, tool_name,
                       preview, risk, status, trace_id, expires_at
                FROM dutybound_approvals
                WHERE approval_id = %s
                """,
                (approval_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return None
        preview = dict(row[5]) if isinstance(row[5], dict) else dict(json.loads(str(row[5])))
        exp = row[9].isoformat().replace("+00:00", "Z") if hasattr(row[9], "isoformat") else str(row[9])
        return {
            "approval_id": str(row[0]),
            "run_id": str(row[1]),
            "tenant_id": str(row[2]),
            "action_hash": str(row[3]),
            "tool_name": str(row[4]),
            "preview": preview,
            "risk": str(row[6]),
            "status": str(row[7]),
            "trace_id": str(row[8]),
            "expires_at": exp,
        }

    async def update_approval(
        self,
        *,
        tenant_id: str,
        approval_id: str,
        status: str,
        approver_sub: str,
        decision_reason: str,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        from psycopg.types.json import Jsonb

        jti = str(receipt["receipt_jti"]) if receipt is not None else None
        receipt_json = Jsonb(receipt) if receipt is not None else None
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(
                """
                UPDATE dutybound_approvals
                SET status = %s,
                    approver_sub = %s,
                    decision_reason = %s,
                    receipt_jti = %s,
                    receipt_json = %s
                WHERE approval_id = %s
                """,
                (status, approver_sub, decision_reason, jti, receipt_json, approval_id),
            )

    async def list_pending_approvals(self, *, tenant_id: str) -> list[dict[str, Any]]:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            cur = await conn.execute(
                """
                SELECT approval_id, run_id, tenant_id, action_hash, tool_name,
                       preview, risk, status, expires_at
                FROM dutybound_approvals
                WHERE status = 'pending'
                ORDER BY created_at DESC
                """
            )
            rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            preview = dict(row[5]) if isinstance(row[5], dict) else dict(json.loads(str(row[5])))
            exp = row[8].isoformat().replace("+00:00", "Z") if hasattr(row[8], "isoformat") else str(row[8])
            out.append(
                {
                    "approval_id": str(row[0]),
                    "run_id": str(row[1]),
                    "tenant_id": str(row[2]),
                    "action_hash": str(row[3]),
                    "tool_name": str(row[4]),
                    "preview": preview,
                    "risk": str(row[6]),
                    "status": str(row[7]),
                    "expires_at": exp,
                }
            )
        return out

    async def record_action_ledger(
        self,
        *,
        idempotency_key: str,
        tenant_id: str,
        run_id: str,
        approval_id: str,
        action_hash: str,
        tool_name: str,
        ticket_id: str,
        result_summary: str,
    ) -> None:
        pool = await self._ensure_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (tenant_id,))
            await conn.execute(
                """
                INSERT INTO dutybound_action_ledger (
                    idempotency_key, tenant_id, run_id, approval_id,
                    action_hash, tool_name, ticket_id, result_summary
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                """,
                (
                    idempotency_key,
                    tenant_id,
                    run_id,
                    approval_id,
                    action_hash,
                    tool_name,
                    ticket_id,
                    result_summary,
                ),
            )


def select_store(store: C1StoreProtocol | None = None) -> C1StoreProtocol:
    """Choose explicit store, PostgresC1Store (when DATABASE_URL is configured), or InMemoryC1Store."""
    if store is not None:
        return store
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url:
        return PostgresC1Store(database_url=db_url)
    mem = InMemoryC1Store()
    mem.seed_from_c1()
    return mem


async def run_postgres_migrations(admin_url: str) -> None:
    """Apply idempotent plain .sql migrations to PostgreSQL 17+ and sync samestack_app password."""
    import psycopg
    from psycopg import sql as pg_sql

    async with await psycopg.AsyncConnection.connect(admin_url, autocommit=True) as conn:
        for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
            await conn.execute(sql_file.read_text(encoding="utf-8"))  # type: ignore[arg-type]
        app_password = os.getenv("SAMESTACK_APP_PASSWORD", "").strip()
        if app_password:
            stmt = pg_sql.SQL("ALTER ROLE samestack_app WITH LOGIN PASSWORD {}").format(
                pg_sql.Literal(app_password)
            )
            await conn.execute(stmt)


async def seed_postgres(admin_url: str, seed_dir: Path = SEED_DIR) -> None:
    """Idempotently load C1 manifest, clauses, lineage, and tenant controls into PostgreSQL 17+."""
    import psycopg
    from psycopg.types.json import Jsonb

    if not (seed_dir / "manifest.json").exists():
        build_c1_seed(seed_dir)
    manifest = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
    clauses = [
        json.loads(ln)
        for ln in (seed_dir / "clauses.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    async with await psycopg.AsyncConnection.connect(admin_url) as conn, conn.transaction():
        for d in manifest["documents"]:
            await conn.execute(
                """
                    INSERT INTO documents (
                        doc_id, version, issuer, doc_type, title, official_ref, issued_on,
                        effective_from, superseded_on, superseded_by, applies_to, source_url,
                        sha256, redistribution, link_only, tenant_id, acl, classification, synthetic
                    ) VALUES (
                        %(doc_id)s, %(version)s, %(issuer)s, %(doc_type)s, %(title)s, %(official_ref)s,
                        %(issued_on)s, %(effective_from)s, %(superseded_on)s, %(superseded_by)s,
                        %(applies_to)s, %(source_url)s, %(sha256)s, %(redistribution)s, %(link_only)s,
                        %(tenant_id)s, %(acl)s, %(classification)s, %(synthetic)s
                    )
                    ON CONFLICT (doc_id) DO UPDATE SET
                        version = EXCLUDED.version,
                        superseded_on = EXCLUDED.superseded_on,
                        superseded_by = EXCLUDED.superseded_by
                    """,
                d,
            )
        for ln in manifest["lineage"]:
            await conn.execute(
                """
                INSERT INTO document_lineage (
                    source_doc_id, target_doc_id, relation_type,
                    effective_from, affected_clauses, evidence_note
                )
                SELECT %(source_doc_id)s, %(target_doc_id)s, %(relation_type)s,
                       %(effective_from)s, %(affected_clauses)s, %(evidence_note)s
                WHERE NOT EXISTS (
                    SELECT 1 FROM document_lineage
                    WHERE source_doc_id = %(source_doc_id)s
                      AND target_doc_id = %(target_doc_id)s
                      AND relation_type = %(relation_type)s
                )
                """,
                ln,
            )
        for c in clauses:
            vec = _deterministic_embedding(c["text_body"], 768)
            vec_str = "[" + ",".join(f"{v:.6f}" for v in vec) + "]"
            await conn.execute(
                """
                    INSERT INTO clauses (
                        clause_id, doc_id, version, effective_from, superseded_on, title,
                        heading_path, page_start, page_end, char_start, char_end, text_body,
                        text_sha256, snapshot_tag, tenant_id, applies_to, embedding,
                        embedding_model, embedding_dims
                    ) VALUES (
                        %(clause_id)s, %(doc_id)s, %(version)s, %(effective_from)s, %(superseded_on)s,
                        %(title)s, %(heading_path)s, %(page_start)s, %(page_end)s, 0, %(char_end)s,
                        %(text_body)s, %(text_sha256)s, %(snapshot_tag)s, %(tenant_id)s,
                        %(applies_to)s, %(embedding)s::halfvec(768), 'qwen3-embedding-0.6b-local', 768
                    )
                    ON CONFLICT (clause_id) DO UPDATE SET
                        text_body = EXCLUDED.text_body,
                        superseded_on = EXCLUDED.superseded_on
                    """,
                {
                    **c,
                    "char_end": len(c["text_body"]),
                    "text_sha256": hashlib.sha256(c["text_body"].encode("utf-8")).hexdigest(),
                    "snapshot_tag": manifest["snapshot_tag"],
                    "embedding": vec_str,
                },
            )
        for t in manifest["tenants"]:
            tid = str(t["tenant_id"])
            cpath = seed_dir / "tenants" / tid / "controls.json"
            if not cpath.exists():
                continue
            controls = json.loads(cpath.read_text(encoding="utf-8"))
            for ctl in controls:
                await conn.execute(
                    """
                    INSERT INTO tenant_controls (tenant_id, control_id, payload)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (tenant_id, control_id) DO UPDATE SET
                        payload = EXCLUDED.payload
                    """,
                    (tid, str(ctl["control_id"]), Jsonb(ctl)),
                )


def load_lexical_query_sql(backend: str | None = None) -> str:
    chosen = backend or os.getenv("SAMESTACK_LEXICAL_BACKEND", "ts_rank_cd")
    filename = "lexical_pg_textsearch.sql" if chosen == "pg_textsearch" else "hybrid_rrf_rls.sql"
    return (QUERIES_DIR / filename).read_text(encoding="utf-8")


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
