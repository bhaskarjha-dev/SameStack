"""PostgreSQL 17+ pgvector and FORCE ROW LEVEL SECURITY integration test (runs in CI pgvector:pg17)."""

from __future__ import annotations

import os
from typing import Any, cast

import psycopg
import pytest
from psycopg import sql as pg_sql
from workloads.db.store import PostgresC1Store, load_lexical_query_sql, run_postgres_migrations, seed_postgres

from samestack.llm import _deterministic_embedding


@pytest.mark.db
@pytest.mark.anyio
async def test_postgres17_force_rls_and_hybrid_rrf() -> None:
    admin_url = os.getenv("DATABASE_ADMIN_URL")
    app_url = os.getenv("DATABASE_URL")
    if not admin_url or not app_url:
        pytest.skip("DATABASE_ADMIN_URL and DATABASE_URL required for live PG17 RLS test")

    await run_postgres_migrations(admin_url)
    await seed_postgres(admin_url)

    q_vec_list = _deterministic_embedding("liquidity buffer", 768)
    query_vec = "[" + ",".join(f"{v:.6f}" for v in q_vec_list) + "]"
    sql = load_lexical_query_sql("ts_rank_cd")

    async with await psycopg.AsyncConnection.connect(app_url) as conn:
        # Without app.tenant_id set, only public rows are visible (zero tenant_a rows)
        async with conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            cur = await conn.execute(
                pg_sql.SQL(cast(Any, sql)),
                {
                    "snapshot_tag": "corpus-fixture-v2",
                    "as_of": "2026-04-15",
                    "include_superseded": False,
                    "applies_to": None,
                    "exclude_doc_ids": [],
                    "exclude_clause_ids": [],
                    "query": "liquidity",
                    "query_vec": query_vec,
                    "candidate_k": 20,
                    "top_k": 10,
                },
            )
            rows_unset = await cur.fetchall()
            assert not any(r[0].startswith("tenant-a-") for r in rows_unset)

        # With tenant_b active, tenant_a internal rows remain strictly hidden by FORCE RLS
        async with conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', 'tenant_b', true)")
            cur_b = await conn.execute("SELECT clause_id FROM clauses WHERE tenant_id = 'tenant_a'")
            assert await cur_b.fetchall() == []

        # With tenant_a active, tenant_a internal policy clause is visible
        async with conn.transaction():
            await conn.execute("SET LOCAL TRANSACTION READ ONLY")
            await conn.execute("SELECT set_config('app.tenant_id', 'tenant_a', true)")
            cur_a = await conn.execute("SELECT clause_id FROM clauses WHERE tenant_id = 'tenant_a'")
            assert len(await cur_a.fetchall()) >= 1

    # Verify PostgresC1Store runtime wrapper end-to-end against PG17
    pg_store = PostgresC1Store(database_url=app_url)
    await pg_store.open()
    try:
        assert await pg_store.ping() is True
        assert await pg_store.get_passage(tenant_id="tenant_b", clause_id="tenant-a-policy-2026#2.1") is None
        assert await pg_store.get_passage(tenant_id="tenant_a", clause_id="tenant-a-policy-2026#2.1") is not None

        controls_a = await pg_store.get_controls(tenant_id="tenant_a")
        assert len(controls_a) >= 1

        await pg_store.put_cached_answer(
            tenant_id="tenant_a",
            snapshot_tag="corpus-fixture-v2",
            as_of="2026-04-15",
            question="pg17 cache test",
            response_json={"answer": "tenant_a_only"},
        )
        assert (
            await pg_store.get_cached_answer(
                tenant_id="tenant_b",
                snapshot_tag="corpus-fixture-v2",
                as_of="2026-04-15",
                question="pg17 cache test",
            )
            is None
        )
        await pg_store.create_run(
            run_id="run-pg-test",
            tenant_id="tenant_a",
            initiator_sub="pg@synthetic",
            state="running",
            snapshot_tag="corpus-fixture-v2",
            circular_ref="RBI-DOR-2026-14",
            checkpoint_id="ckpt-pg",
        )
        ev = await pg_store.emit_event(
            tenant_id="tenant_a",
            run_id="run-pg-test",
            trace_id="0" * 32,
            event_type="run.started",
            payload={"tenant_id": "tenant_a"},
        )
        assert ev["seq"] == 1
        assert await pg_store.get_run(tenant_id="tenant_b", run_id="run-pg-test") is None
    finally:
        await pg_store.close()
