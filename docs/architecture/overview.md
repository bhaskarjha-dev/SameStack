# SameStack Architecture Overview

SameStack deploys the identical three-service regulatory compliance application (**CiteRight**, **Dutybound**, and **ControlRoom**) across **Google Cloud**, **AWS**, local **Docker Compose**, and a zero-egress **self-hosted profile** using pinned non-root `C7` OCI images.

```mermaid
flowchart TB
  UI["ControlRoom (Next.js 16 + Zod RunEvent BFF)"]
  CR["CiteRight (FastAPI + C3 HTTP/SSE + Stateless MCP 2026-07-28)"]
  DB["Dutybound (FastAPI + C4 SSE + A2A v1.0 + Guardrails)"]
  TS["Dutybound Tools (Isolated Zero-Role Sandbox)"]
  PG[("PostgreSQL 17+ (pgvector halfvec HNSW + FORCE RLS + lexical(q,k))")]
  LLM["C5 Custom SDK Router (llm.py: google-genai, anthropic, openai, bedrock)"]
  OTEL["C6 Pinned OpenTelemetry GenAI Adapter"]

  UI --> CR & DB
  DB -->|"MCP /mcp + W3C traceparent"| CR
  DB -->|"Idempotency Key"| TS
  CR & DB --> PG
  CR & DB --> LLM
  CR & DB --> OTEL
```

## Key Design Invariants

1. **Split Foundation and Timed Stack:** Long-lived registries, OIDC federation, budget alerts, and billing sinks live in `infra/{gcp,aws}/foundation/`; ephemeral compute, KMS, secrets, and PostgreSQL 17+ resources live in `infra/{gcp,aws}/stack/` tagged with `load_run`.
2. **Database Isolation (`FORCE RLS`):** Migrations execute under a privileged schema owner, while runtime services connect as non-owner `samestack_app` with `SET LOCAL app.tenant_id` enforced on clauses, exact-match cache, runs, events, approvals, and action ledgers.
3. **Custom SDK Router (`llm.py`):** Routes logical aliases (`chat-default`, `chat-cheap`, `judge`, `embed`, `guard`, `rerank`) across official SDKs and local OpenAI-compatible servers without proxy dependencies.
4. **KMS Asymmetric Signing:** Approval receipts (`receipt_jti`) are signed via Cloud KMS (`EC_SIGN_P256_SHA256`) or AWS KMS (`ECC_NIST_P256`), avoiding long-lived private keys in container environment variables.
