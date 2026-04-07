-- Migration 002: Non-owner runtime role and FORCE ROW LEVEL SECURITY across tenant-scoped tables.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'samestack_app') THEN
        CREATE ROLE samestack_app LOGIN PASSWORD 'samestack_dev';
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO samestack_app;
GRANT SELECT, INSERT, UPDATE ON documents, document_lineage, clauses, exact_answer_cache,
    dutybound_runs, dutybound_events, dutybound_approvals, dutybound_action_ledger, tenant_controls TO samestack_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO samestack_app;

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS documents_tenant_isolation ON documents;
CREATE POLICY documents_tenant_isolation ON documents
    USING (tenant_id = 'public' OR tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE clauses ENABLE ROW LEVEL SECURITY;
ALTER TABLE clauses FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS clauses_tenant_isolation ON clauses;
CREATE POLICY clauses_tenant_isolation ON clauses
    USING (tenant_id = 'public' OR tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE exact_answer_cache ENABLE ROW LEVEL SECURITY;
ALTER TABLE exact_answer_cache FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS cache_tenant_isolation ON exact_answer_cache;
CREATE POLICY cache_tenant_isolation ON exact_answer_cache
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE dutybound_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE dutybound_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS runs_tenant_isolation ON dutybound_runs;
CREATE POLICY runs_tenant_isolation ON dutybound_runs
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE dutybound_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE dutybound_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS events_tenant_isolation ON dutybound_events;
CREATE POLICY events_tenant_isolation ON dutybound_events
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE dutybound_approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE dutybound_approvals FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS approvals_tenant_isolation ON dutybound_approvals;
CREATE POLICY approvals_tenant_isolation ON dutybound_approvals
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE dutybound_action_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE dutybound_action_ledger FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ledger_tenant_isolation ON dutybound_action_ledger;
CREATE POLICY ledger_tenant_isolation ON dutybound_action_ledger
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

ALTER TABLE tenant_controls ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_controls FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS controls_tenant_isolation ON tenant_controls;
CREATE POLICY controls_tenant_isolation ON tenant_controls
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
