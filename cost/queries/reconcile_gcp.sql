-- Reconcile GCP BigQuery pre-credit gross usage lines against predicted run cost.
SELECT
    load_run,
    COUNT(*) AS line_count,
    ROUND(SUM(gross_cost_usd), 6) AS billed_gross_usd,
    ROUND(SUM(CASE WHEN CAST(usage_start_utc AS TIMESTAMPTZ) >= CAST(? AS TIMESTAMPTZ) THEN gross_cost_usd ELSE 0.0 END), 6) AS post_destroy_usd
FROM bq_export
WHERE load_run = ?
GROUP BY load_run;
