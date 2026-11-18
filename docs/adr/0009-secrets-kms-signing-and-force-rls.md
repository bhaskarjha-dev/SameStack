# ADR-P9: Secrets Injection, Cloud/AWS KMS Asymmetric Signing, and PostgreSQL FORCE RLS

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Approval receipts for Dutybound external writes (`C4` `receipt_jti`) and database tenant isolation (`C1` `tenant_a`–`tenant_e`) must remain tamper-evident even if an application container process or read-only query path is compromised. Storing symmetric HMAC secrets or ECDSA private keys inside container environment variables increases blast radius and breaks key-rotation boundaries.

## Decision

1. **Secrets injection by reference:** All API keys and DB DSNs live in **GCP Secret Manager** / **AWS Secrets Manager** and mount via Cloud Run `value_source` / ECS `secrets` references. Images never bake secrets.
2. **Cloud KMS / AWS KMS asymmetric token-broker signing:** Dutybound signs approval receipts (`ES256` / `ECDSA_SHA_256`) using asymmetric keys stored inside **Cloud KMS** (`EC_SIGN_P256_SHA256`) or **AWS KMS** (`ECC_NIST_P256`), exporting only the public key for verification. Local offline tests use an ephemeral in-process ECDSA key adapter matching the exact signature verifier interface.
3. **Non-owner PostgreSQL 17+ `FORCE ROW LEVEL SECURITY`:** Migrations run under a privileged admin role (`DATABASE_ADMIN_URL`), while runtime services connect as non-owner `samestack_app` inside explicit transactions setting `SET LOCAL app.tenant_id = '<tenant>'`, enforcing fail-closed isolation across chunks, cache entries, runs, and approvals.

## Rejected Alternatives

1. **Static HS256 shared signing secret in environment variables:** Allows any container process or env dump to forge approval receipts without KMS audit trails.
2. **Application-layer `WHERE tenant_id = ?` filtering alone:** A single missed SQL clause leaks cross-tenant data; `FORCE RLS` enforces tenant boundaries inside the database engine.

## Consequences

- Every approval decision produces a verifiable cryptographic audit receipt traceable to a KMS key version (`ID4`, `ID5`).
- Cross-tenant probe suites verify zero rows leak when tenant context is unset or forged (`DN4`).

## Revisit Trigger

Support KMS multi-region replica keys if active-active multi-region failover is added beyond single-region reference stacks.
