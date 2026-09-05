-- Reconcile AWS CUR 2.0 / FOCUS gross unblended usage lines against predicted run cost.
SELECT
    load_run,
    COUNT(*) AS line_count,
    ROUND(SUM(line_item_unblended_cost), 6) AS billed_gross_usd,
    ROUND(SUM(CASE WHEN CAST(usage_start_utc AS TIMESTAMPTZ) >= CAST(? AS TIMESTAMPTZ) THEN line_item_unblended_cost ELSE 0.0 END), 6) AS post_destroy_usd
FROM aws_cur_export
WHERE load_run = ?
GROUP BY load_run;
