"""Unit tests for PostgresC1Store SQL bindings and select_store backend selection (zero live DB needed)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from typing import Any

import pytest
from workloads.db.store import InMemoryC1Store, PostgresC1Store, select_store


class _FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    async def fetchone(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self) -> None:
        self.executed: list[tuple[str, Any]] = []
        self.canned_rows: list[tuple[Any, ...]] = []

    @asynccontextmanager
    async def transaction(self) -> Any:
        yield self

    async def execute(self, stmt: Any, params: Any = None) -> _FakeCursor:
        sql_str = stmt if isinstance(stmt, str) else getattr(stmt, "string", str(stmt))
        self.executed.append((sql_str.strip(), params))
        return _FakeCursor(self.canned_rows)


class _FakePool:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn
        self.closed = False

    @asynccontextmanager
    async def connection(self) -> Any:
        yield self._conn

    async def close(self) -> None:
        self.closed = True


def test_select_store_respects_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    mem = select_store()
    assert isinstance(mem, InMemoryC1Store)

    monkeypatch.setenv("DATABASE_URL", "postgresql://samestack_app:pw@127.0.0.1:5432/samestack")
    pg = select_store()
    assert isinstance(pg, PostgresC1Store)


@pytest.mark.anyio
async def test_postgres_store_enforces_rls_and_readonly_transactions() -> None:
    conn = _FakeConn()
    store = PostgresC1Store(database_url="postgresql://samestack_app:pw@127.0.0.1:5432/samestack")
    store._pool = _FakePool(conn)  # type: ignore[assignment]

    conn.canned_rows = [
        (
            "rbi-dor-2026-14#4.2",
            "rbi-dor-2026-14",
            date(2026, 2, 10),
            ["nbfc"],
            4,
            4,
            0,
            42,
            "NBFC-ICC liquidity stress reporting within 15 days.",
            "https://rbi.org.in/synthetic/rbi-dor-2026-14",
            False,
            0.032787,
        )
    ]
    hits = await store.search_clauses(
        tenant_id="tenant_a",
        query="liquidity stress",
        query_vec=[0.1] * 768,
        top_k=3,
    )
    assert len(hits) == 1
    assert hits[0]["clause_id"] == "rbi-dor-2026-14#4.2"
    assert conn.executed[0][0] == "SET LOCAL TRANSACTION READ ONLY"
    assert conn.executed[1] == ("SELECT set_config('app.tenant_id', %s, true)", ("tenant_a",))

    # Cache round-trip sets tenant_id cleanly
    conn.executed.clear()
    await store.put_cached_answer(
        tenant_id="tenant_b",
        snapshot_tag="corpus-fixture-v2",
        as_of="2026-11-28",
        question="q",
        response_json={"answer": "ok"},
    )
    assert conn.executed[0] == ("SELECT set_config('app.tenant_id', %s, true)", ("tenant_b",))
    assert "INSERT INTO exact_answer_cache" in conn.executed[1][0]

    # Run + Event emission + Approval + Action ledger execute under tenant RLS
    conn.executed.clear()
    conn.canned_rows = [("2026-11-28T06:00:00Z",)]
    run = await store.create_run(
        run_id="run-1",
        tenant_id="tenant_a",
        initiator_sub="u@synthetic",
        state="running",
        snapshot_tag="corpus-fixture-v2",
        circular_ref="RBI-DOR-2026-14",
        checkpoint_id="ckpt-1",
    )
    assert run["run_id"] == "run-1"

    conn.canned_rows = [(1, "2026-11-28T06:00:01Z")]
    ev = await store.emit_event(
        tenant_id="tenant_a",
        run_id="run-1",
        trace_id="0" * 32,
        event_type="run.started",
        payload={"ok": True},
    )
    assert ev["seq"] == 1
    assert any("FOR UPDATE" in sql for sql, _ in conn.executed)

    await store.record_action_ledger(
        idempotency_key="idem-1",
        tenant_id="tenant_a",
        run_id="run-1",
        approval_id="apr-1",
        action_hash="a" * 64,
        tool_name="create_ticket",
        ticket_id="TCK-1",
        result_summary="ok",
    )
    assert any("INSERT INTO dutybound_action_ledger" in sql for sql, _ in conn.executed)
    await store.close()
