# ADR-P6: VPC Network Isolation, Egress Controls, and Tool Sandbox Separation

- **Status:** Accepted
- **Date:** 2026-06-24

## Context

Compliance agents ingest untrusted external regulatory circulars and execute side-effecting action tools. If the agent runtime or tool sandbox shares unrestricted network egress or broad cloud IAM permissions with database/LLM credentials, prompt-injection or SSRF flaws can pivot into cloud metadata or cross-tenant exfiltration.

## Decision

Enforce network and IAM separation across both clouds:
- **PostgreSQL non-public access:** Cloud SQL connects over Private Service Access / private VPC path (with authorized-network fallback logged if serverless VPC connector timing dictates during trial spikes); RDS sits in private isolated VPC subnets with Security Group ingress strictly from ECS Fargate security groups on TCP `5432`.
- **Isolated no-role tool container (`dutybound-tools`):** Runs as a separate Cloud Run service / ECS Fargate task bound to an IAM service account / task role with **zero** cloud API, Secret Manager, KMS, or database permissions.
- **Self-hosted zero-egress profile:** Enforces an outbound egress guard verifying zero DNS lookups or HTTP calls leave localhost/internal Compose networks for LLM or embedding operations (`AC7`).

## Rejected Alternatives

1. **Executing side-effecting or web-fetch tools inside the primary Dutybound orchestrator container:** Violates least privilege by exposing database DSNs, KMS keys, and LLM API credentials to tool execution code.
2. **Provisioning multi-AZ NAT Gateways on every ephemeral AWS timed run:** Heavy multi-AZ NAT setups add idle hourly charges and slow teardown; minimal single-path or VPC-endpoint/public-subnet-without-public-DB-ingress patterns are evaluated against budget and timing targets (`ADR-P8`).

## Consequences

- `DN1`–`DN6` automated checks validate private database security groups, isolated no-role tool container identity, and `FORCE RLS` fail-closed queries.

## Revisit Trigger

Add full PrivateLink / Cloud Armor private ingress mesh if customer compliance targets mandate air-gapped VPC-only control planes.
