# ADR-P8: Gross Pre-Credit Billing Export Reconciliation via DuckDB

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Running ephemeral stacks inside GCP `$300` Free Trial and AWS `$200` Free Plan credits makes net-invoice totals equal zero (`₹0` out-of-pocket), masking true customer unit economics unless gross pre-credit usage lines are reconciled against per-request application metering (`AC5`).

## Decision

Instrument every timed run with a unique `load_run` identifier applied both as cloud resource labels/tags and inside async load-driver JSONL usage telemetry (`src/samestack/load/driver.py`), including container cold-start startup/first-request latency measurements. Reconcile predicted gross cost (infrastructure uptime prorated + token cost from `configs/prices.yaml`) against sanitized BigQuery billing exports (GCP pre-credit gross cost) and AWS Data Exports CUR 2.0 / FOCUS Parquet/CSV files using **DuckDB** SQL queries (`cost/queries/reconcile_{gcp,aws}.sql`), enforcing:

`abs(predicted_gross - billed_gross) / billed_gross <= 0.15` and zero post-destroy charges.

## Rejected Alternatives

1. **Reconciling against net cash invoices (`cost + credits = 0`):** Hides actual unit economics on free-trial accounts and fails to validate customer production cost models.
2. **Static `Infracost` estimates alone:** Estimates ignore token variance, NAT/egress spikes, DB provisioning rounding, and retry multipliers measured during real load runs.
3. **Spinning up Spark or BigQuery compute jobs for small run CSVs:** Adds latency and external dependencies when in-process DuckDB queries local sanitized billing exports in milliseconds.

## Consequences

- Billing reconciliation scripts stay fast, offline-reproducible, and deterministic once sanitized exports are saved under `results/reconcile/`.
- Cold starts and cross-cloud port breakages are logged alongside cost deltas in `docs/port-notes.md`.

## Revisit Trigger

Extend DuckDB queries if GCP or AWS alters BigQuery / CUR 2.0 FOCUS column schemas.
