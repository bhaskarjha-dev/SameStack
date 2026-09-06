# ADR-P10: Azure Equivalents, Regional Quotas, and Model Armor Parity Gap

- **Status:** Accepted
- **Date:** 2026-09-06

## Context

Enterprise customers evaluating multi-cloud portability frequently run Azure alongside GCP and AWS and ask how SameStack components map across all three hyperscalers, how Mumbai (`asia-south1` / `ap-south-1`) capacity quotas affect model endpoints, and whether AWS provides a drop-in managed equivalent to Google Cloud Model Armor v4.

## Decision

Document exact service parity, explicit gaps, and quota fallback rules in [`docs/parity.md`](../parity.md):
- **Azure Equivalents (by name):**
  - Compute: **Azure Container Apps** (serverless HTTP/jobs parity with Cloud Run v2 and ECS Fargate).
  - Edge OIDC: **Microsoft Entra ID** + **Azure Front Door** / Container Apps built-in Easy Auth token validation.
  - Database: **Azure Database for PostgreSQL Flexible Server (PG 17+)** with `pgvector` and `ts_rank_cd`.
  - Model & Guardrails: **Azure AI Foundry** (Azure OpenAI / MaaS) + **Azure AI Content Safety** (`Prompt Shields` / groundedness).
  - Key & Secret Management: **Azure Key Vault** (secrets + HSM/asymmetric signing keys).
  - Cost Export & IaC: **Azure Cost Management Exports (FOCUS)** + Terraform/OpenTofu `azurerm` provider.
- **Model Armor v4 AWS Gap:** Google Cloud deploys managed **Model Armor v4** templates (`google-cloud-modelarmor`). AWS has **no 1:1 standalone API peer** with identical prompt-injection/DLP/CSAM template semantics independent of Bedrock (`Amazon Bedrock Guardrails` operates tightly inside Bedrock Invoke/ApplyGuardrail APIs with distinct policy constructs and regional limits). SameStack deploys Model Armor v4 on GCP, documents Bedrock Guardrails / structural screening differences explicitly as a security parity gap in `docs/parity.md` and `docs/threat-model/aws.md`, and avoids substituting unapproved third-party classifier containers (`zero Llama Guard 4`).
- **Regional Quota Strategy:** Primary regions target Mumbai (`asia-south1` on GCP, `ap-south-1` on AWS) for Indian financial data residency, with declarative variable fallback to `us-central1` (GCP) and `us-east-1` (AWS) whenever Model Armor v4 or Bedrock inference profiles lack Mumbai quota during timed runs.

## Rejected Alternatives

1. **Deploying Llama Guard 4 containers on GPU instances to fake Model Armor parity on AWS:** Violates `zero Llama Guard 4` stack rules, breaks `< 30 min` / `< $5` ephemeral GPU budget constraints, and hides real managed-service differences from reviewers.
2. **Hardcoding `asia-south1` / `ap-south-1` in HCL without region overrides:** Causes immediate trial-run failure if a regional GenAI endpoint has zero quota.

## Consequences

- Reviewers get an explicit, unvarnished multi-cloud parity table covering GCP, AWS, Azure, and self-hosted deployments.

## Revisit Trigger

Update `docs/parity.md` if AWS launches an account-wide standalone guardrail service or expands Bedrock Guardrails regional parity in `ap-south-1`.
