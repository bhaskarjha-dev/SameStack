# AWS STRIDE Threat Model

Scope: ECS Fargate (`citeright`, `dutybound`, `dutybound-tools`, `controlroom`), HTTPS ALB + Cognito (`ES256`), RDS PostgreSQL 17+, AWS KMS, Secrets Manager, and Amazon Bedrock. Every mitigation links directly to automated verification IDs.

| ID | STRIDE Category | Threat Scenario | Control & Mitigation | Linked Verification |
|---|---|---|---|---|
| AWS-S1 | Spoofing | Direct VPC or forged caller sends spoofed `X-Amzn-Oidc-Data` header | `EdgeAuthVerifier` (`SAMESTACK_AUTH_MODE=alb`) verifies `ES256` signature and enforces header `signer == ALB_EXPECTED_ARN` | `ID3`, `ID4`, `test_alb_signer_mismatch_rejected` |
| AWS-S2 | Spoofing | Long-lived IAM user access keys leak from CI | GitHub OIDC IAM role (`aws_iam_openid_connect_provider.github`) scopes trust condition to `repo:bhaskarjha-dev/samestack:*` | `verify_aws_stack_contract` |
| AWS-T1 | Tampering | Forged approval receipt or duplicate write action execution | AWS KMS `ECC_NIST_P256` (`SIGN_VERIFY`) signs `receipt_jti`; tool sandbox deduplicates strictly by SHA-256 `idempotency_key` | `ID6`, `WL4`, `test_kms_receipt_tamper_rejected`, `test_gcp_and_aws_kms_receipt_signers_mocked` |
| AWS-T2 | Tampering | Prompt injection via ingested circular (**Model Armor gap**) | AWS lacks a 1:1 standalone Model Armor peer; `GuardrailScreener` enforces structural assurance + records explicit gap flag (`aws_parity_gap_noted = true`) | `DN3`, `test_guardrail_blocks_injection` |
| AWS-R1 | Repudiation | Missing audit trail across ALB, ECS tasks, and RDS writes | W3C `traceparent` + `C6` OpenTelemetry spans flow from ControlRoom BFF through Dutybound A2A/SSE and CiteRight MCP over private `samestack.local` Cloud Map | `WL5`, `test_c6_span_propagation_and_redaction` |
| AWS-I1 | Information Disclosure | Public internet or unauthorized task connects to RDS PostgreSQL 17 | `publicly_accessible = false`, `storage_encrypted = true`, `aws_security_group.rds` permits TCP `5432` strictly from `aws_security_group.ecs.id` (`0` CIDR `0.0.0.0/0` rules), plus `FORCE RLS` | `DN1`, `DN4`, `DN5`, `DN6`, `test_postgres_store_enforces_rls_and_readonly_transactions` |
| AWS-I2 | Information Disclosure | Database DSNs, external model calls, or API keys leak | Secrets inject via `aws_secretsmanager_secret`; `EgressMonitor` enforces zero external egress on self-hosted runs | `verify_aws_stack_contract`, `test_egress_monitor_allows_loopback_blocks_external` |
| AWS-D1 | Denial of Service | Timed test run leaks orphaned resources or exceeds `$200` Free Plan credits | Ex-ante `$5` forecast gate, AWS Budgets `$5`/`$15` alerts, `ResourceGroupsTaggingAPI` residue sweep, and 45-min TTL reaper | `LC3`, `LC5`, `CM1`, `CM5` |
| AWS-E1 | Elevation of Privilege | Compromised tool sandbox accesses Bedrock, KMS, or Secrets Manager | `aws_iam_role.tools_task` has zero inline or attached IAM policies; `dutybound:approve` scope strictly gated | `ID5`, `test_tool_sandbox_isolation` |
