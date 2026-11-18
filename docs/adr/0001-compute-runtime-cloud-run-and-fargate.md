# ADR-P1: Compute Runtime Selection (Cloud Run v2 and ECS Fargate)

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

SameStack deploys three container workloads (`citeright`, `dutybound` API/tools, and `controlroom`) plus two one-off database jobs (`migrate` and `seed`) inside ephemeral per-run environments that must stand up and tear down cleanly within 30 minutes while running identical non-root OCI image digests (`C7`).

## Decision

Select serverless container runtimes on both clouds:
- **Google Cloud:** `Cloud Run v2` services (`min_instance_count = 0`) paired with `Cloud Run v2 Jobs` for idempotent `migrate` and `seed` steps.
- **AWS:** `ECS Fargate` services on a per-run cluster paired with ECS `run-task` definitions for `migrate` and `seed`.

## Rejected Alternatives

1. **Google Agent Engine / Agent Runtime vs Cloud Run v2:** Managed agent runtimes couple orchestration framing to provider-specific deployment envelopes, obscure exact container digest pinning across clouds, and prevent running the exact same Next.js BFF, FastAPI HTTP/SSE, and stateless MCP OCI images identically on both GCP and AWS.
2. **Amazon Bedrock AgentCore vs ECS Fargate:** Bedrock AgentCore imposes proprietary runtime wrapping and diverges from portable Fargate task definitions, complicating cross-cloud parity, ALB Cognito JWT assertion verification, and isolated zero-IAM-role tool sandbox tasks.
3. **AWS App Runner:** Closed to new customers in 2026 and lacks private VPC RDS + ALB Cognito `ES256` OIDC parity.
4. **GKE Autopilot / EKS:** Cluster control-plane bootstrap and node provisioning push clean create-plus-destroy cycles near or past the 30-minute boundary and add idle baseline costs during ephemeral runs.

## Consequences

- Both clouds consume identical pinned OCI container digests (`C7`).
- Scale-to-zero on Cloud Run v2 (`min_instance_count = 0`) and fast Fargate task teardown keep timed run billing tightly bounded.
- Cold-start latencies on Cloud Run and ECS Fargate become first-class measured metrics in `docs/port-notes.md`.

## Revisit Trigger

Re-evaluate if managed agent runtimes support raw multi-container OCI pods with portable edge OIDC headers and sub-5-minute Terraform provisioning and destruction.
