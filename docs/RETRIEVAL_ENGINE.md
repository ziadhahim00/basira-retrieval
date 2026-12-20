# Retrieval routes

| Mode | Unfiltered | With material_types | Retrieval |
|---|---|---|---|
| lexical | E_LEXICAL_V1 | E_LEXICAL_V2 | Arabic normalization, SQLite FTS5 BM25, strategy D and E4 reference rules |
| semantic | E_SEMANTIC_V2 | E_SEMANTIC_V2 | Reference guard over frozen V1 multilingual E5 exact dot-product search, best chunk per document |
| hybrid | E_HYBRID_V1 | E_HYBRID_V2 | Weighted reciprocal rank fusion, protected references |

Hybrid takes 50 candidates per branch. Each lexical rank contributes 0.6/(60 + rank) and each semantic rank contributes 0.4/(60 + rank). A missing candidate contributes zero on that side. A resolved reference follows the protected original lookup. Ambiguous or invalid recognized references get an explicit status. This planned route is distinct from switching engines on failure. V2 filters eligible candidates before truncation.

The adapter uses the profile only for omitted engine selection. It disables lexical fallback. Use the returned engine_id and route for diagnostics. S0 permits at most 20 records and an evidence budget of 36,000 characters per response. Scores from different routes have different meanings. There is no calibrated answerability threshold.

See [frozen implementations](../frozen) for exact tie handling and [development comparison](../tools/regression.py) for rank checks. Run the packaged harness from the root. Historical standalone reproduction scripts refer to the research workspace.
