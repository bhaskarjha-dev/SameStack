# ADR-P7: Terraform and OpenTofu Parity with Split Roots

- **Status:** Accepted
- **Date:** 2026-07-09

## Context

Enterprise customers frequently standardize on either Terraform (BUSL-1.1) or OpenTofu (MPL-2.0) and enforce automated drift checks on deployed infrastructure. Additionally, mixing long-lived state buckets, registries, and OIDC identity providers with short-lived per-run compute/database resources prevents clean under-30-minute creation and zero-residue destruction.

## Decision

1. **OpenTofu-compatible HCL subset:** All modules under `infra/` target HCL constructs valid under both **Terraform 1.12+ / 1.17.x** and **OpenTofu 1.9+ / 1.13.x**, passing `tofu fmt`, `tofu validate`, `tofu test` (`mock_provider`), `tofu plan`, and `terraform test` in CI.
2. **Split Foundation and Stack roots:**
   - `infra/{gcp,aws}/foundation/`: Long-lived state buckets (`use_lockfile = true` on AWS S3, zero DynamoDB lock tables), Artifact Registry / ECR, Cloud Build / CodeBuild projects, GitHub OIDC WIF/IAM, budget hard stops, and BigQuery / CUR 2.0 billing sinks.
   - `infra/{gcp,aws}/stack/`: Ephemeral per-run resources tagged/labelled with `load_run` and created/destroyed inside the `< 30 min` window.
3. **Automated CI Drift Detection (`C5` IaC-Drift Contract):** Scheduled and manual `.github/workflows/drift.yml` runs `tofu plan -detailed-exitcode` (`0` clean, `2` drift detected, `1` failure) emitting schema-validated JSON matching `contracts/c5/iac-drift.schema.json`.

## Rejected Alternatives

1. **AWS CDK or Pulumi:** Introduces external language runtimes and diverges from standard declarative HCL tooling (`tofu` / `terraform`).
2. **Legacy AWS S3 + DynamoDB Terraform state locking:** Deprecated in favor of native S3 lockfiles (`use_lockfile = true`), avoiding extra DynamoDB table provisioning and residue.
3. **Single monolithic Terraform root:** Destroying a monolithic root deletes Artifact Registry/ECR images, OIDC federation, and billing export sinks needed for post-run reconciliation.

## Consequences

- Per-run stacks remain cleanly disposable with zero residual compute or database resources (`LC3`).
- Every billable resource inside `stack/` carries `load_run` metadata.

## Revisit Trigger

Adjust HCL constraints only if provider major upgrades diverge between OpenTofu and Terraform registries.
