# Contract C7: Container Deployment Environment

All SameStack containers (`citeright-ref`, `dutybound-ref`, `dutybound-tools`, `controlroom-ref`) are non-root multi-stage OCI images sharing identical container digests across local Docker Compose, Google Cloud Run v2, AWS ECS Fargate, and the self-hosted profile.

## Required Runtime Probes & CLI Subcommands

- Liveness probe: `GET /healthz` -> `200 {"status": "ok"}`
- Readiness probe: `GET /readyz` -> `200 {"status": "ready"}` (`503` if required backing store unreachable)
- Graceful shutdown: handles `SIGTERM`, drains active HTTP/SSE connections, flushes OTel span batch processor.
- Idempotent jobs: `migrate` and `seed` execute as separate Cloud Run Jobs / ECS one-off tasks prior to service rollout.

## Environment Variables

| Variable | Required | Default | Secret | Purpose |
|---|---|---|---|---|
| `PORT` | Yes | `8000` (`3000` UI) | No | HTTP listener port |
| `SAMESTACK_SERVICE` | Yes | - | No | `citeright`, `dutybound`, `dutybound-tools`, `controlroom` |
| `SAMESTACK_CLOUD` | No | `local` | No | `local`, `gcp`, `aws`, `self-hosted` |
| `SAMESTACK_AUTH_MODE` | Yes | `oidc` | No | `iap`, `alb`, `oidc`, or `dev-insecure` |
| `OAUTH_ISSUER` | When `oidc` | - | No | Expected OIDC issuer URI |
| `OAUTH_AUDIENCE` | When `iap`/`oidc` | - | No | Expected audience claim (`IAP` aud or RS URI) |
| `OAUTH_JWKS_URL` | When `oidc` | - | No | JWKS URL or local keyset path |
| `ALB_EXPECTED_ARN` | When `alb` | - | No | Required `signer` header value for AWS ALB ES256 JWT validation |
| `DATABASE_URL` | Yes (API/Jobs) | - | Yes | PostgreSQL 17+ connection URI (`samestack_app` non-owner role) |
| `DATABASE_ADMIN_URL` | Jobs only | - | Yes | Privileged role URI used only by `migrate` and `seed` jobs |
| `SAMESTACK_SNAPSHOT_TAG` | No | `corpus-fixture-v2` | No | Active C1 snapshot tag |
| `SAMESTACK_LEXICAL_BACKEND` | No | `ts_rank_cd` | No | Lexical SQL seam behind `lexical(q, k)`: `ts_rank_cd` or `pg_textsearch` |
| `REPLAY_MODE` | No | `0` | No | `1` enables deterministic offline synthesis without external API calls |
| `MODELS_CONFIG_PATH` | No | `configs/models.yaml` | No | Alias-to-provider routing table (or `configs/models.selfhosted.yaml`) |
| `PRICES_CONFIG_PATH` | No | `configs/prices.yaml` | No | Dated public token list-price table |
| `GEMINI_API_KEY` | Live Gemini | - | Yes | Secret Manager / Secrets Manager reference |
| `ANTHROPIC_API_KEY` | Optional | - | Yes | Secret Manager / Secrets Manager reference |
| `OPENAI_API_KEY` | Optional | - | Yes | Secret Manager / Secrets Manager reference |
| `GROQ_API_KEY` | Optional | - | Yes | Secret Manager / Secrets Manager reference |
| `MISTRAL_API_KEY` | Optional | - | Yes | Secret Manager / Secrets Manager reference |
| `GCP_PROJECT_ID` | Live GCP | - | No | GCP project ID for Model Armor v4 and Cloud KMS |
| `MODEL_ARMOR_LOCATION` | Live GCP | `us-central1` | No | Model Armor v4 regional endpoint |
| `MODEL_ARMOR_TEMPLATE` | Live GCP | - | No | Model Armor v4 template ID |
| `KMS_KEY_RESOURCE` | Cloud KMS | - | No | Cloud KMS asymmetric signing key version or AWS KMS key ARN |
| `AWS_REGION` | Live AWS | `ap-south-1` | No | AWS region for Bedrock and KMS |
| `BEDROCK_PROFILE_ID` | Live AWS | - | No | Tagged Bedrock Application Inference Profile ARN/ID |
| `CITERIGHT_URL` | Dutybound/UI | `http://citeright:8000` | No | Base URL for C3 HTTP/MCP service |
| `DUTYBOUND_URL` | ControlRoom | `http://dutybound:8001` | No | Base URL for C4 SSE / A2A service |
| `TOOL_SANDBOX_URL` | Dutybound | `http://dutybound-tools:8002` | No | Isolated no-role tool execution container URL |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Optional | - | No | OTLP/HTTP collector endpoint for C6 traces |
| `TRACE_LOG_CONTENT` | No | `false` | No | Keep `false` outside local dev so message bodies never enter spans |
| `LOAD_RUN_ID` | Timed runs | `local` | No | Billing label/tag value for per-run reconciliation |
