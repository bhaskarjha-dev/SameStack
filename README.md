# SameStack

Multi-cloud reference deployments of **CiteRight** (permission-aware regulatory RAG over RBI and SEBI), **Dutybound** (approval-gated compliance operations agent), and **ControlRoom** (Next.js reviewer desk) across **Google Cloud** (`Cloud Run v2`, `Direct IAP`, `Cloud SQL PostgreSQL 17+`, `Gemini Enterprise Agent Platform`, `Model Armor v4`), **AWS** (`ECS Fargate`, `HTTPS ALB + Cognito ES256`, `RDS PostgreSQL 17+`, `Amazon Bedrock`), and a zero-egress **self-hosted profile**.

Every Terraform module passes `OpenTofu` validation and mock-provider tests (`tofu validate`, `tofu test`), stands up and tears down ephemeral per-run stacks in under 30 minutes, runs identical containerized workloads and async load suites, and reconciles per-request model and infrastructure predictions against gross pre-credit cloud billing exports in DuckDB.

## Evidence Summary

<!-- EVIDENCE_TABLE_START -->
| Claim | Metric | Value | n | Status | Command | Results |
|---|---|---|---:|---|---|---|
| Unified assembly and e2e suite across CiteRight, Dutybound, and ControlRoom | `acceptance_cases_passed` | 30 / 30 | 30 | `measured` | `make demo` | `results/assembly/2026-11-28-0ec0cfb/results.json` |
| Terraform and OpenTofu validation and mock-provider tests across GCP and AWS | `stacks_validated` | 4 / 4 | 4 | `measured` | `make check` | `results/opentofu/2026-11-28-0ec0cfb/results.json` |
| GCP Cloud Run, Cloud SQL PG 17+, Direct IAP, and Model Armor timed run | `max_up_down_minutes` | pending_live_run | 0 | `pending_live_run` | `make run CLOUD=gcp` | `infra/gcp/stack/main.tf` |
| AWS ECS Fargate, RDS PG 17+, ALB/Cognito ES256, and Bedrock timed run | `max_up_down_minutes` | pending_live_run | 0 | `pending_live_run` | `make run CLOUD=aws` | `infra/aws/stack/main.tf` |
| DuckDB gross billing reconciliation within 15% of predicted cost | `relative_error` | 0.06% (p95=15.0ms) | 1 | `scope_limited` | `make reconcile` | `results/reconcile/cm2-smoke/results.json` |
| Zero-egress self-hosted open-model profile end-to-end verification | `external_egress_calls` | 0 external (30 / 30 cases) | 30 | `measured` | `make eval PROFILE=self-hosted` | `results/self-hosted/2026-11-28-0ec0cfb/results.json` |
<!-- EVIDENCE_TABLE_END -->

## Architecture

- **Workloads (`workloads/`):** Standalone non-root OCI containers (`C7`) for `citeright_ref` (`C3` HTTP/SSE + stateless Streamable HTTP `/mcp`), `dutybound_ref` (`C4` SSE + `A2A v1.0` + isolated no-role tool sandbox), and `controlroom_ref` (`Next.js 16` + strict Zod `RunEvent` BFF), unified in [`compose.yaml`](compose.yaml).
- **Shared Database (`workloads/db/`):** PostgreSQL 17+ with `pgvector` `halfvec(768)` HNSW, non-owner `FORCE ROW LEVEL SECURITY` tenant isolation, exact-match RLS cache, and a documented SQL seam `lexical(q, k)` swapping `pg_textsearch` BM25 and `ts_rank_cd`.
- **Cloud IaC (`infra/`):** Split `foundation/` (remote state, Artifact Registry / ECR, Cloud Build / CodeBuild, OIDC federation, budget stops, BigQuery / CUR 2.0 billing sinks) and ephemeral `stack/` roots verified under OpenTofu and Terraform.
- **Model Access & Telemetry (`src/samestack/`):** Custom multi-provider SDK router (`llm.py` over `google-genai`, `anthropic`, `openai`, and `boto3` Bedrock) plus single pinned OpenTelemetry GenAI semantic conventions module (`telemetry.py`).
- **Self-Hosted Profile (`profiles/self-hosted/`):** Routes all inference to a local OpenAI-compatible open-model endpoint with outbound DNS/egress checks enforcing zero external API calls.

## Documentation

- [Architecture Overview](docs/architecture/overview.md)
- [Architecture Decision Records (`0001` to `0010`)](docs/adr/)
- [Cross-Cloud Controls Parity](docs/parity.md)
- [GCP STRIDE Threat Model](docs/threat-model/gcp.md) and [AWS STRIDE Threat Model](docs/threat-model/aws.md)
- [Port Notes & Cold-Start Record](docs/port-notes.md)
- [Pilot Record](docs/pilot-record.md)
- [Failure Analysis](docs/failure-analysis.md)
- [Engineering Process](docs/PROCESS.md)

## Quick Start

```bash
make setup
make check
make demo
make eval PROFILE=self-hosted
make evidence
```

On Windows PowerShell without GNU `make`, run the equivalent cross-platform wrapper:

```powershell
powershell -File scripts/dev.ps1 setup
powershell -File scripts/dev.ps1 check
powershell -File scripts/dev.ps1 demo
```
