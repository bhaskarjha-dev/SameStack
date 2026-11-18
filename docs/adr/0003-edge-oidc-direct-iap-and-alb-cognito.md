# ADR-P3: Edge OIDC Authentication (Direct IAP vs ALB + Cognito ES256)

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Every service endpoint (`ControlRoom` UI, `CiteRight` API/MCP, `Dutybound` API/A2A) must sit behind cloud-native OIDC identity verification (`AC4`) without exposing unauthenticated public endpoints or paying for idle cloud load-balancer infrastructure where avoidable.

## Decision

- **Google Cloud:** Enable **Cloud Run Direct IAP** (`iap_enabled = true` on `google_cloud_run_v2_service`) without provisioning an external HTTPS Application Load Balancer. The app verifies `X-Goog-IAP-JWT-Assertion` (`ES256`, issuer `https://cloud.google.com/iap`, expected audience).
- **AWS:** Place an **HTTPS Application Load Balancer** with `authenticate-oidc` backed by **Amazon Cognito** in front of ECS Fargate services. The app validates `X-Amzn-Oidc-Data` (`ES256` fetched from `https://public-keys.auth.elb.<region>.amazonaws.com/<kid>`) and strictly verifies the JWT header `signer` equals the configured ALB ARN.

## Rejected Alternatives

1. **Cloud Run External HTTPS Load Balancer + Backend Service + Cloud Armor + IAP:** Adds static forwarding rules, SSL certificate wait times that frequently exceed 15-25 minutes, and unnecessary per-hour LB charges when Direct IAP handles browser OAuth and service-account ID tokens directly on Cloud Run.
2. **AWS API Gateway HTTP API JWT authorizer without ALB:** Breaks sticky SSE streaming behavior and diverges from standard ECS ALB OIDC target-group patterns.
3. **Trusting application-level headers without signature + `signer` verification:** Rejected because VPC-internal callers or misconfigured target groups could spoof `X-Amzn-Oidc-Data` or `X-Goog-Authenticated-User-Email` headers (`ID3`).

## Consequences

- Direct IAP requires fallback contingency documentation (`docs/port-notes.md`) for personal non-Organization GCP accounts where OAuth brand configuration can restrict IAP client provisioning.
- Both clouds enforce fail-closed identity validation inside `src/samestack/auth.py`.

## Revisit Trigger

Switch GCP from Direct IAP to External HTTPS LB + IAP if personal trial projects without Cloud Identity Organizations block Direct IAP token issuance during live runs.
