-- GCP Cloud SQL PostgreSQL 17+ pg_textsearch BM25 challenger CTE behind the identical lexical(q, k) seam.
WITH filtered AS (
    SELECT
        c.clause_id,
        c.doc_id,
        c.version,
        c.applies_to,
        c.page_start,
        c.page_end,
        c.char_start,
        c.char_end,
        c.text_body,
        c.embedding,
        d.source_url,
        d.link_only
    FROM clauses c
    JOIN documents d ON d.doc_id = c.doc_id
    WHERE c.snapshot_tag = %(snapshot_tag)s
      AND c.effective_from <= %(as_of)s
      AND (%(include_superseded)s OR c.superseded_on IS NULL OR c.superseded_on > %(as_of)s)
      AND (%(applies_to)s::TEXT IS NULL OR %(applies_to)s = ANY(c.applies_to))
      AND NOT (c.doc_id = ANY(%(exclude_doc_ids)s::TEXT[]))
      AND NOT (c.clause_id = ANY(%(exclude_clause_ids)s::TEXT[]))
),
lexical AS (
    SELECT
        clause_id,
        ROW_NUMBER() OVER (
            ORDER BY text_body <@> to_bm25query(%(query)s, 'idx_clauses_bm25') ASC, clause_id ASC
        ) AS rnk
    FROM filtered
    LIMIT %(candidate_k)s
),
dense AS (
    SELECT
        clause_id,
        ROW_NUMBER() OVER (
            ORDER BY embedding <=> %(query_vec)s::halfvec(768) ASC, clause_id ASC
        ) AS rnk
    FROM filtered
    WHERE (1.0 - (embedding <=> %(query_vec)s::halfvec(768))) > 0.15
    LIMIT %(candidate_k)s
)
SELECT
    f.clause_id,
    f.doc_id,
    f.version,
    f.applies_to,
    f.page_start,
    f.page_end,
    f.char_start,
    f.char_end,
    f.text_body,
    f.source_url,
    f.link_only,
    COALESCE(1.0 / (60.0 + l.rnk), 0.0) + COALESCE(1.0 / (60.0 + d.rnk), 0.0) AS rrf_score
FROM filtered f
LEFT JOIN lexical l ON l.clause_id = f.clause_id
LEFT JOIN dense d ON d.clause_id = f.clause_id
WHERE l.clause_id IS NOT NULL OR d.clause_id IS NOT NULL
ORDER BY rrf_score DESC, clause_id ASC
LIMIT %(top_k)s;
