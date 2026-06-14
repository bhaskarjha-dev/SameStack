# ADR-P5: Lexical Search Parity (`pg_textsearch` vs `ts_rank_cd`) Behind `lexical(q, k)`

- **Status:** Accepted
- **Date:** 2026-06-14

## Context

Regulatory retrieval relies on exact circular identifiers, section numbers, and numerical thresholds alongside dense semantic search. While Cloud SQL for PostgreSQL 17+ supports advanced extensions such as `pg_textsearch` BM25 (and self-hosted PostgreSQL can install custom extensions), Amazon RDS for PostgreSQL 17+ provides built-in `tsvector` + GIN indexes + `ts_rank_cd` without custom BM25 extensions.

## Decision

Define a single stable SQL CTE contract `lexical(q, k)` inside [`workloads/db/queries/`](../../workloads/db/queries/):
- **Default / AWS RDS body (`ts_rank_cd`):** Stored `GENERATED ALWAYS AS (to_tsvector('simple', text_body))` column with a `GIN` index scored via `ts_rank_cd(tsv, plainto_tsquery('simple', :query), 32)`. Documentation explicitly labels this FTS rank (never BM25).
- **GCP / Challenger body (`pg_textsearch`):** Selected via `SAMESTACK_LEXICAL_BACKEND=pg_textsearch` using BM25 index scoring when running on Cloud SQL / PG builds with `pg_textsearch` enabled, falling back safely to `ts_rank_cd` if the extension is absent.

Both legs feed identical Reciprocal Rank Fusion (`k = 60`) with `FORCE ROW LEVEL SECURITY`.

## Rejected Alternatives

1. **Running self-managed PostgreSQL with custom BM25 extensions on GCE/EC2:** Eliminates managed DB operational parity, adds OS patching overhead, and defeats Cloud SQL vs RDS comparison.
2. **Deploying Amazon OpenSearch solely for BM25 parity:** Increases AWS stand-up time and baseline cost disproportionately for an ephemeral stack.
3. **Calling `ts_rank_cd` "BM25" in documentation or parity tables:** Rejected as technically inaccurate; term-frequency normalization and IDF behavior differ measurably.

## Consequences

- Application Python code never branches on lexical SQL syntax; swapping backends is an environment variable + SQL template selection.
- Retrieval parity and score-distribution differences between `pg_textsearch` and `ts_rank_cd` are documented explicitly in [`docs/parity.md`](../parity.md).

## Revisit Trigger

Promote `pg_textsearch` to the cross-cloud default immediately if AWS RDS for PostgreSQL adds native `pg_textsearch` extension support.
