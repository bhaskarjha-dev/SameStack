# Port Notes, Cold Starts, and Compatibility Findings

This document records empirical compatibility breakages and latency observations discovered while porting the identical workload across local environments, OpenTofu/Terraform mock runs, Google Cloud, and AWS.

## Cold-Start and Latency Observations

- **Local 3-service HTTP assembly (`REPLAY_MODE=1`):** Measured during offline verification runs (`results/assembly/` and `results/usage/demo-local.jsonl`); cloud cold-start measurements (`Cloud Run min_instance_count=0` vs `ECS Fargate` task pull/startup) remain marked `pending_live_run` until timed cloud runs execute.
- **Database provisioning critical path:** Both `Cloud SQL PostgreSQL 17` and `RDS PostgreSQL 17` dominate `make up` wall-clock time; keeping `db-f1-micro` and `db.t4g.micro` with `deletion_protection = false` and `skip_final_snapshot = true` keeps teardown cleanly below 30 minutes.

## What Broke in the Port (and Fixes Applied)

1. **AWS RDS `pg_textsearch` unavailability (`ADR-P5`):**
   - *Breakage:* Managed AWS RDS for PostgreSQL 17+ does not provide the `pg_textsearch` BM25 extension available on Cloud SQL / self-hosted builds.
   - *Fix:* Isolated the lexical leg behind a single SQL CTE interface `lexical(q, k)` (`workloads/db/queries/hybrid_rrf_rls.sql` using `tsvector` + `GIN` + `ts_rank_cd` vs `lexical_pg_textsearch.sql`), selectable via `SAMESTACK_LEXICAL_BACKEND` without altering Python query code.
2. **AWS `Model Armor v4` parity gap (`ADR-P10`):**
   - *Breakage:* GCP provides standalone managed prompt-injection/URI screening (`google_model_armor_template` + `google-cloud-modelarmor`), whereas AWS provides no 1:1 standalone service outside Bedrock Guardrails.
   - *Fix:* `GuardrailScreener` (`src/samestack/guardrails.py`) logs `aws_parity_gap_noted = true` under AWS while preserving structural screening parity and documenting the exact control difference in `docs/parity.md`.
3. **OpenTofu `mock_provider` ARN validation on `aws_ecs_task_definition`:**
   - *Breakage:* Running `tofu test` with an empty `mock_provider "aws" {}` caused OpenTofu to generate random unprefixed strings for `aws_iam_role.*.arn`, triggering AWS provider schema validation errors (`"execution_role_arn" ... is an invalid ARN: arn: invalid prefix`).
   - *Fix:* Configured explicit `mock_resource` ARN defaults inside `infra/aws/stack/tests/aws.tftest.hcl` for `aws_iam_role`, `aws_ecs_task_definition`, `aws_bedrock_inference_profile`, `aws_kms_key`, `aws_lb`, and `aws_secretsmanager_secret`.
4. **Windows Host Development Parity (PostgreSQL 18 without `pgvector` + no GNU `make`):**
   - *Breakage:* Windows PostgreSQL 18 installations without compiled `pgvector` binaries cannot execute `CREATE EXTENSION vector`, and GNU `make` is absent on stock Windows PowerShell.
   - *Fix:* Added `scripts/dev.ps1` + `uv run samestack ...` CLI parity alongside `Makefile`, plus `InMemoryC1Store` parity alongside async `PostgresC1Store` (`psycopg_pool.AsyncConnectionPool`) while keeping `pgvector/pgvector:pg17` live database tests active in Docker Compose and GitHub Actions CI.
5. **OpenTofu v1.13.10 + Terraform v1.17.2 Dual-Lockfile & Direct IAP S2S Parity:**
   - *Breakage:* Running both `tofu` and `terraform` sequentially against the same stack root causes lockfile incompatibility because OpenTofu writes `registry.opentofu.org/...` entries while Terraform writes `registry.terraform.io/...`; additionally, AWS ECS rejects unconditional `load_balancer` blocks when `acm_certificate_arn = ""`, and OpenTofu represents Cloud Run v2 Job `env` blocks as sets rather than indexable lists.
   - *Fix:* `scripts/record_tofu_results.py` and CI clear `.terraform.lock.hcl` before each init while isolating Terraform state under `TF_DATA_DIR=.terraform-tf`; `infra/aws/stack/main.tf` uses a conditional `dynamic "load_balancer"` block + private Cloud Map (`samestack.local`) + NAT egress; `infra/gcp/stack` binds `roles/run.invoker` strictly for Google's IAP service agent alongside per-service `roles/iap.httpsResourceAccessor` S2S grants and Metadata OIDC token minting.
6. **Live Local RTX 3500 Ada 12 GB EngineRoom Evaluation & Zero-Egress Enforcement:**
   - *Observation:* Running `samestack eval --profile self-hosted --live --model qwen3:8b` against a local CUDA OpenAI-compatible server on `NVIDIA RTX 3500 Ada 12 GB` exposed two subtleties: small open-weights models sometimes wrap bracketed `clause_id` values or echo user query terms on refusal, and `anyio`/`httpcore` skips `socket.getaddrinfo` for raw IP literals (`127.0.0.1`).
   - *Fix:* Normalized refused CiteRight answers cleanly without echoing query tokens, stripped bracket noise around cited clause IDs, added `_clean_json_text()` + progressive OpenAI `response_format` fallback in `llm.py`, and upgraded `EgressMonitor` (`src/samestack/runner/egress_guard.py`) to intercept both `socket.getaddrinfo` and `socket.socket.connect` (`30/30` live GPU cases passed with `0` external egress calls).
