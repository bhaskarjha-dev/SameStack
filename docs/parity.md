# Cross-Cloud Controls and Service Parity

Comparison across **Google Cloud**, **AWS**, **Microsoft Azure** (architectural equivalents mapped by service name), and the **Self-Hosted EngineRoom Profile**.

| Capability | Google Cloud | AWS | Azure Equivalent | Self-Hosted Profile | Parity Notes & Gaps |
|---|---|---|---|---|---|
| Serverless Containers | Cloud Run v2 (`min_instance_count = 0`) + Cloud Run Jobs | ECS Fargate + One-Off ECS Tasks | Azure Container Apps + Container Apps Jobs | Docker Compose (`compose.yaml` + `compose.selfhosted.yaml`) | Identical non-root `C7` OCI images |
| Container Registry & Build | Artifact Registry + Cloud Build (`cloudbuild.yaml`) | ECR (immutable tags) + CodeBuild (`buildspec.yml`) | Azure Container Registry + ACR Tasks | Local OCI build | Same digest across clouds |
| Edge OIDC Authentication | Direct IAP (`iap_enabled = true`, `ES256`) | HTTPS ALB + Cognito (`ES256`, `signer == ALB ARN`) | Microsoft Entra ID + Azure Front Door / Easy Auth | Internal network / local OIDC | GCP avoids external LB cost |
| Relational + Vector + Cache | Cloud SQL PostgreSQL 17+ (`pgvector` `halfvec` HNSW, `FORCE RLS`) | RDS PostgreSQL 17+ (`pgvector` `halfvec` HNSW, `FORCE RLS`) | Azure Database for PostgreSQL Flexible Server (PG 17+) | Local `pgvector/pgvector:pg17` | Identical schema & RLS policy SQL |
| Lexical Search `lexical(q, k)` | `pg_textsearch` BM25 (challenger) / `ts_rank_cd` (default) | `ts_rank_cd` (`GIN` on `tsvector`) | `ts_rank_cd` (`GIN` on `tsvector`) | `ts_rank_cd` or `pg_textsearch` | `pg_textsearch` unavailable on AWS RDS (`ADR-P5`) |
| Model Access (`llm.py`) | Gemini Enterprise Agent Platform (`google-genai`) | Amazon Bedrock tagged Application Inference Profiles (`boto3`) | Azure AI Foundry (`openai` / inference endpoints) | Local OpenAI-compatible vLLM / SGLang (`EngineRoom`) | Zero egress on self-hosted (`AC7`) |
| Input/Output Guardrails | **Google Cloud Model Armor v4** (`google-cloud-modelarmor`) | **Parity Gap:** No 1:1 standalone AWS equivalent; structural screening + optional Bedrock Guardrails | Azure AI Content Safety (`Prompt Shields`) | Structural screening (`structural-assurance`) | AWS Model Armor gap tracked explicitly (`ADR-P10`) |
| Asymmetric Receipt Signing | Cloud KMS (`EC_SIGN_P256_SHA256`) | AWS KMS (`ECC_NIST_P256`) | Azure Key Vault (EC P-256 HSM/Software key) | Ephemeral in-memory P-256 ECDSA | Private key never enters app memory |
| Secrets & CI Federation | Secret Manager + Workload Identity Federation | Secrets Manager + IAM OIDC Provider | Azure Key Vault Secrets + Entra Federated Credentials | `.env` / local secret mounts | Zero static keys in CI |
| IaC & State Locking | Terraform / OpenTofu + GCS state bucket | Terraform / OpenTofu + S3 (`use_lockfile = true`) | Terraform / OpenTofu + Azure Storage Blob | Compose YAML + OpenTofu HCL | Zero DynamoDB lock tables |
| Billing Export & Reconciliation | BigQuery pre-credit billing export + DuckDB | AWS Data Exports CUR 2.0 / FOCUS S3 + DuckDB | Azure Cost Management FOCUS export + DuckDB | GPU-hour list-price table | Reconciled via `load_run` tag/label |
