-- Migration 001: Core PostgreSQL 17+ tables for CiteRight, Dutybound, and exact-match cache.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    version DATE NOT NULL,
    issuer TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    title TEXT NOT NULL,
    official_ref TEXT NOT NULL,
    issued_on DATE NOT NULL,
    effective_from DATE NOT NULL,
    superseded_on DATE NULL,
    superseded_by TEXT NULL,
    applies_to TEXT[] NOT NULL,
    source_url TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    redistribution TEXT NOT NULL,
    link_only BOOLEAN NOT NULL DEFAULT FALSE,
    tenant_id TEXT NOT NULL,
    acl TEXT[] NOT NULL,
    classification TEXT NOT NULL,
    synthetic BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS document_lineage (
    id BIGSERIAL PRIMARY KEY,
    source_doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    target_doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (relation_type IN ('amends', 'supersedes', 'repeals')),
    effective_from DATE NOT NULL,
    affected_clauses TEXT[] NOT NULL DEFAULT '{}',
    evidence_note TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS clauses (
    clause_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    version DATE NOT NULL,
    effective_from DATE NOT NULL,
    superseded_on DATE NULL,
    title TEXT NOT NULL,
    heading_path TEXT[] NOT NULL,
    page_start INTEGER NOT NULL,
    page_end INTEGER NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    text_body TEXT NOT NULL,
    text_sha256 TEXT NOT NULL,
    snapshot_tag TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    applies_to TEXT[] NOT NULL,
    embedding halfvec(768) NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dims INTEGER NOT NULL DEFAULT 768,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(title, '') || ' ' || text_body)) STORED
);

CREATE INDEX IF NOT EXISTS idx_clauses_embedding_hnsw
    ON clauses USING hnsw (embedding halfvec_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_clauses_tsv_gin
    ON clauses USING gin (tsv);

CREATE INDEX IF NOT EXISTS idx_clauses_tenant_snapshot
    ON clauses (tenant_id, snapshot_tag, effective_from);

CREATE TABLE IF NOT EXISTS exact_answer_cache (
    cache_key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    snapshot_tag TEXT NOT NULL,
    as_of_date DATE NOT NULL,
    question_sha256 TEXT NOT NULL,
    response_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dutybound_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    initiator_sub TEXT NOT NULL,
    state TEXT NOT NULL,
    reason_code TEXT NULL,
    snapshot_tag TEXT NOT NULL,
    circular_ref TEXT NOT NULL,
    checkpoint_id TEXT NOT NULL,
    lease_epoch INTEGER NOT NULL DEFAULT 1,
    needs_bu_clarification BOOLEAN NOT NULL DEFAULT FALSE,
    assessment_summary JSONB NULL,
    ticket_ids TEXT[] NOT NULL DEFAULT '{}',
    total_tokens INTEGER NOT NULL DEFAULT 0,
    total_cost_inr DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE dutybound_runs
    ADD COLUMN IF NOT EXISTS needs_bu_clarification BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS dutybound_events (
    run_id TEXT NOT NULL REFERENCES dutybound_runs(run_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    tenant_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_ts TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload JSONB NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS dutybound_approvals (
    approval_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES dutybound_runs(run_id) ON DELETE CASCADE,
    tenant_id TEXT NOT NULL,
    action_hash TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    preview JSONB NOT NULL,
    risk TEXT NOT NULL,
    status TEXT NOT NULL,
    trace_id TEXT NOT NULL DEFAULT '00000000000000000000000000000000',
    approver_sub TEXT NULL,
    decision_reason TEXT NULL,
    receipt_jti TEXT NULL,
    receipt_json JSONB NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE dutybound_approvals
    ADD COLUMN IF NOT EXISTS trace_id TEXT NOT NULL DEFAULT '00000000000000000000000000000000';

CREATE TABLE IF NOT EXISTS tenant_controls (
    tenant_id TEXT NOT NULL,
    control_id TEXT NOT NULL,
    payload JSONB NOT NULL,
    PRIMARY KEY (tenant_id, control_id)
);

CREATE TABLE IF NOT EXISTS dutybound_action_ledger (
    idempotency_key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    approval_id TEXT NOT NULL,
    action_hash TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    result_summary TEXT NOT NULL,
    executed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
