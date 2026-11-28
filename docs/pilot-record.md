# Pilot Record (Synthetic Compliance Simulation)

> Scope notice: This pilot record covers synthetic simulated compliance operations across five fictional Indian regulated entities (`tenant_a` through `tenant_e`). No external customer, employer, or production regulatory workflow data is included.

## 1. Problem

Enterprise compliance teams reviewing RBI and SEBI regulatory updates must verify exact effective dates (`as_of` supersession), ensure internal policies never leak across business units or tenants, capture human maker-checker sign-offs prior to external ticketing, and predict unit economics across GCP, AWS, and air-gapped self-hosted deployments before committing infrastructure budgets.

## 2. Reviewers (Simulated Roles)

- **Chief Compliance Officer (`approver-cco@synthetic.local`):** Holds `dutybound:approve` scope in ControlRoom; reviews `approval.requested` action previews, clause quotes, and risk levels before cryptographic KMS receipt issuance.
- **Compliance Analyst (`analyst@synthetic.local`):** Queries CiteRight (`citeright:read`) and triggers Dutybound impact runs (`dutybound:run`) without approval authority (`HTTP 403` enforced on `/decide`).
- **Platform Security Reviewer:** Audits STRIDE threat models, PostgreSQL `FORCE RLS` cross-tenant probes, zero-role tool sandbox isolation, and OpenTofu drift outputs.

## 3. Architecture

- **Workloads:** CiteRight (`C3` HTTP/SSE + stateless `/mcp`), Dutybound (`C4` SSE + `A2A v1.0` `working` approvals + `dutybound-tools` no-role sandbox), and ControlRoom (`Next.js 16` + Zod `RunEvent` BFF) backed by `PostgreSQL 17+` (`pgvector` `halfvec(768)` HNSW + `FORCE RLS` + exact-match cache).
- **Cloud Targets:** Identical non-root OCI digests across GCP (`Cloud Run v2` + `Direct IAP` + `Cloud SQL PG 17+` + `Model Armor v4`), AWS (`ECS Fargate` + `ALB/Cognito ES256` + `RDS PG 17+` + `Bedrock`), and `profiles/self-hosted/` (`EngineRoom` local OpenAI-compatible serving).

## 4. Costs

- **Offline / PR CI:** Zero external spend (`REPLAY_MODE=1`, mock OpenTofu/Terraform tests across all 4 roots, deterministic C1 seed).
- **Local RTX 3500 Ada 12 GB Self-Hosted Profile:** Verified end-to-end live GPU inference (`qwen3:8b` over loopback EngineRoom OpenAI-compatible API, `30 / 30` cases passed, `0` external DNS/socket calls).
- **Predicted Per-Run Cloud Ceiling:** Ex-ante forecasts (`make forecast`) enforce `<= $5.00` USD per timed run on both GCP and AWS, assuming 50% exact-match cache hits and scale-to-zero Cloud Run instances.
- **Measured Gross Billing Reconciliation:** Live DuckDB reconciliation against BigQuery and AWS CUR 2.0 exports remains tagged `pending_live_run` until timed cloud runs execute (`results/reconcile/cm2-smoke/` verifies the DuckDB formula offline as `scope_limited`).

## 5. Risks

- **Direct IAP OAuth brand restrictions:** Personal non-Organization GCP accounts may require switching from Direct IAP to External HTTPS LB + IAP (`ADR-P3`).
- **AWS `Model Armor` parity gap:** AWS lacks a standalone 1:1 equivalent to GCP Model Armor v4, leaving structural pattern screening + optional Bedrock Guardrails (`ADR-P10`).
- **Regional GenAI quota limits:** `asia-south1` / `ap-south-1` model capacity shortages trigger fallback to `us-central1` / `us-east-1`.

## 6. What Changed During Build

- Standardized lexical retrieval behind `lexical(q, k)` (`ts_rank_cd` vs `pg_textsearch`) instead of assuming uniform BM25 extensions across Cloud SQL and RDS (`ADR-P5`).
- Replaced third-party proxy libraries with `src/samestack/llm.py` over pinned official SDKs (`google-genai`, `anthropic`, `openai`, `boto3`) and switched Terraform state locking to native S3 `use_lockfile = true` without DynamoDB (`ADR-P4`, `ADR-P7`).
- Wired async `PostgresC1Store` (`psycopg_pool.AsyncConnectionPool` with `SET LOCAL TRANSACTION READ ONLY` and `set_config('app.tenant_id', ...)`), Cloud KMS asymmetric `EC_SIGN_P256_SHA256` receipt signing, GCP Direct IAP S2S token minting, AWS private Cloud Map discovery + NAT egress, and ControlRoom Metadata OIDC header forwarding.
- Updated `aws.tftest.hcl` and `gcp.tftest.hcl` mock provider defaults and set expressions after empirical OpenTofu 1.13.10 and Terraform 1.17.2 runs across all four infrastructure roots.
