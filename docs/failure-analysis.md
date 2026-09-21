# Failure Analysis and Mitigations

| Failure Mode | Detection Mechanism | Observed / Simulated Outcome | Mitigation Implemented |
|---|---|---|---|
| Missing or spoofed edge OIDC identity | `ID1`, `ID3` | Rejected with `HTTP 401` when `X-Goog-IAP-JWT-Assertion` is missing or `X-Amzn-Oidc-Data` header `signer != ALB_EXPECTED_ARN` | Fail-closed `EdgeAuthVerifier` in `src/samestack/auth.py` |
| Unauthorized approval attempt (`dutybound:approve` absent) | `ID5` | Analyst token attempting `/v1/approvals/{id}/decide` blocked with `HTTP 403` | Scope check before KMS signing and tool dispatch |
| Cross-tenant data leak via RAG search, MCP, or cache | `DN4`, `DN5`, `DN6` | Tenant B queries return `found=false, error="not found"` on Tenant A passages and cache miss on Tenant A answers | PostgreSQL `FORCE ROW LEVEL SECURITY` + tenant-keyed cache primary key |
| Prompt injection inside untrusted circular text | `DN3` | Input containing instruction-override / canary exfiltration patterns transitions run cleanly to `state="rejected"`, `reason_code="guardrail_blocked"` | Pre-reasoning and pre-citation `GuardrailScreener` (`Model Armor v4` / structural) |
| Duplicate side-effect execution on approval retry | `WL4` | Second approval submission returns `idempotent: true` without creating duplicate tickets | Deterministic SHA-256 `idempotency_key` ledger in `dutybound-tools` |
| IaC drift or unauthenticated plan error | `CM3`, `drift.py` | `tofu plan -detailed-exitcode` cleanly distinguishes `0` (`clean`), `2` (`drift_detected`), and missing credential skips (`plan_skipped_no_creds`) | `contracts/c5/iac-drift.schema.json` + `.github/workflows/drift.yml` |
