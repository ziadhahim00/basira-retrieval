# What the evaluation supports

Held-out evaluation with AI-assisted relevance judgments.

| Engine | nDCG@10 | Recall@10 | Precision@10 |
|---|---:|---:|---:|
| E0 | 0.4476 | 0.2937 | 0.3684 |
| Lexical | 0.6044 | 0.4190 | 0.5368 |
| Semantic | 0.6770 | 0.4577 | **0.6895** |
| Hybrid | **0.6969** | **0.4877** | 0.6579 |

![Metrics at ten](../media/Evaluation.svg)

## Design and exposure

The protocol was locked before opening the test split. A topic-grouped split separated 56 development and 24 test IDs. The audit found no shared IDs or identical normalized query strings and no documented test-based tuning. Two older shared worksheets each contained 771 test-tagged rows. Both were excluded. A historical specification cited one query as a template example. These checks cannot exclude undocumented exposure. The opened set must not be reused as a fresh holdout.

Four systems contributed their top ten. The union contained 498 query-document pairs. Targeted lookup of original records added 86 pairs. AI reviewers saw full text without engine identities, scores or ranks. There was no independent human assessment. Of 584 pairs, 75 positives including 55 direct hits came from outside every top ten. Coverage was complete for returned items at ten. Deeper results and the full corpus remain incompletely judged.

Grades range from unrelated (0) and insufficient (1) to useful (2) and direct (3). nDCG uses gain 2^grade − 1 and log2(rank + 1) discount against the common pool ideal. Recall divides hits by known positives of grade 2 or higher. Precision divides by ten including empty slots. Means weight the 19 eligible queries equally. Five queries without known positives were analyzed separately. Every system returned results on all five. nDCG measures ranking quality.

## Interpretation

Hybrid gained 0.2493 over E0, about 55.7% relative. It won 13, tied 3 and lost 3 against Lexical. The paired difference was +0.0925 with a 95% percentile bootstrap interval of +0.0456 to +0.1403 (10,000 query resamples, seed 9009). Against Semantic the interval was −0.1002 to +0.1608. The sample cannot establish superiority over Semantic. All systems resolved one of two reference cases. Hadith recall fell from 0.2024 for Lexical to 0.1319 for Hybrid. Fatwas dominate the pool. There were no explicit filters in the test queries.

## Windows CPU v1

The approved 104/104 tests and the following performance results come from Sprint 9. Hybrid cold start took 21.06 s, peak RAM reached 1.820 GB and P95 was 577.5 ms internally and 560.4 ms over HTTP. Separate runs explain why subtracting them does not measure network overhead.

Each system served 194 measured calls across 56 internal, 56 HTTP, 50 repeated and 32 concurrent requests. Ordered IDs agreed and receipts were unique per system. Hybrid achieved 5.77 requests/s with four workers in the short concurrent exercise. RSS increased by 28.46 MB over that phase. No long-duration stability claim follows.

On an isolated full copy, four inserts followed by one disable left three new active records. The update reused 137,500 vectors from 71,837 unchanged documents and encoded three vectors. Internal update time was 3.719 s and wall time 25.1 s. Dense engines rejected the stale index and found the new evidence after updating. The source database stayed unchanged. A separate 24-request switch test rejected an obsolete receipt after rollback.

## Audit trail

[Groups](../evidence/groups.csv) · [Bootstrap](../evidence/bootstrap.csv) · [Runtime measurements](../evidence/windows.csv)

[Development replay](../tools/regression.py) compares 1,064 archived ordered lists across all six versions. It checks exact document order and V2 routes, methods and reference states. It does not rejudge the test set or compare floating-point scores. Use the [validation procedure](OPERATIONS.md).
