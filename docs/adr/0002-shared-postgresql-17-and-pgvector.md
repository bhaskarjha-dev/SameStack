# ADR-P2: Shared PostgreSQL 17+ with pgvector Across Services

- **Status:** Accepted
- **Date:** 2026-04-24

## Context

CiteRight requires relational metadata, temporal supersession lineage, lexical search, `halfvec(768)` HNSW vector retrieval, row-level tenant isolation, and an exact-match answer cache. Dutybound requires transactional agent run state, crash-resume checkpoints, worker leases, approval records, and idempotent side-effect ledgers.

## Decision

Standardize on a single **PostgreSQL 17+** instance per stack (`Cloud SQL for PostgreSQL 17` on GCP, `Amazon RDS for PostgreSQL 17` on AWS, and `pgvector/pgvector:pg17` in Compose) with `pgvector` `halfvec(768)` HNSW indexes (`hnsw.iterative_scan = relaxed_order`).

## Rejected Alternatives

1. **Dedicated managed vector databases (Pinecone, Qdrant Cloud, Vertex AI Vector Search, Amazon OpenSearch Serverless):** Adding a separate vector store duplicates tenant ACL enforcement outside PostgreSQL `FORCE ROW LEVEL SECURITY`, adds minimum monthly standby charges (especially OpenSearch Serverless OCU floors) incompatible with low-budget ephemeral runs, and slows provisioning beyond the 30-minute window.
2. **PostgreSQL 18 hardcoding across clouds:** Rejected as a hard cloud pin until both Cloud SQL and RDS expose identical extension and parameter parity on 18.x; migrations remain compatible with PG 17+.
3. **Separate databases per microservice:** Running two managed Cloud SQL or RDS instances per timed stack doubles provisioning time and idle hourly cost without changing security boundaries, which are enforced per schema and role.

## Consequences

- One transactional ACID boundary covers permissions, embeddings, lexical indexes, exact-match cache, and agent write ledgers.
- Database stand-up time dominates stack provisioning latency and is tracked explicitly in timed lifecycle metrics.

## Revisit Trigger

Split vector or agent state stores only if single-instance write IOPS or HNSW memory footprint exceeds vertical scaling limits under production load.
