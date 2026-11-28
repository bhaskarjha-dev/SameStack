# Engineering Process

SameStack follows specification-first, contract-verified, and test-gated engineering across five incremental stages.

## Development Workflow

1. **Contracts and ADRs First:**
   - Cross-service schemas live under `contracts/` (`c1` corpus manifest, `c2` run results, `c3` OpenAPI 3.1, `c4` `RunEvent` + A2A card, `c5` IaC drift report, `c7` container env contract, `c8` evidence schema).
   - Ten Architecture Decision Records (`docs/adr/0001` through `0010`) lock compute runtime, shared PostgreSQL 17+, edge OIDC, custom SDK router, lexical SQL parity, VPC isolation, OpenTofu parity, billing reconciliation, KMS signing / `FORCE RLS`, and Azure/Model Armor parity before cloud provisioning.

2. **Hand-Authored Security, SQL, and IaC Cores:**
   - SQL migrations and `lexical(q, k)` RRF queries (`workloads/db/`) maintain explicit `FORCE ROW LEVEL SECURITY` policies without ORM abstractions.
   - `src/samestack/auth.py` and `src/samestack/llm.py` implement edge JWT validation, KMS asymmetric signing, and direct official-SDK model routing with explicit unit and property tests (`Hypothesis`).
   - All Terraform/OpenTofu HCL modules carry `mock_provider` `.tftest.hcl` suites verified by `tofu validate` and `tofu test`.

3. **Automated Verification and Hygiene Gates:**
   - `scripts/check_hygiene.py` enforces secret/state exclusions, dependency allowlists, zero broken STRIDE test links, and clean ADR structure.
   - CI and local checks run `Ruff`, `pyrefly`, `pytest`, `ControlRoom` (`tsc`, `biome`, `vitest`, `next build`), `OpenTofu` + `Terraform` across all four roots, `Gitleaks`, and `zizmor`, plus live local GPU `samestack eval --profile self-hosted --live` verification with runtime `EgressMonitor` socket guards.

4. **Honest Evidence Reporting (`C8`):**
   - `evidence.json` and the `README.md` evidence table compile solely from executed artifacts under `results/`, distinguishing local verified assemblies (`measured` / `scope_limited`) from unexecuted live cloud timed runs (`pending_live_run`).
