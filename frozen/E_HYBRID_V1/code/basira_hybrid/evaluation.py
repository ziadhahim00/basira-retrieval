"""Evaluation with the UNCHANGED Sprint 3 metrics.py through the frozen E_LEXICAL_V1 runner's evaluate(), so every
engine (lexical, semantic, hybrid) is scored by the same code as in Sprints 4 and 5. Evaluation labels (category,
answerability, judgments) are used ONLY here, never in retrieval.
"""
import collections

from . import paths

paths.setup_sys_path()
import run_experiments as RUNNER          # noqa: E402  frozen Sprint 4 runner (imports Sprint 3 metrics.py)
import metrics as M                       # noqa: E402

from .data import dev_queries, sha256_file  # noqa: E402

load_judgments = RUNNER.load_judgments


def evaluate(runs, judg, queries=None):
    queries = queries or dev_queries()
    ev = RUNNER.evaluate(runs, queries, judg)
    qmeta = {q['query_id']: q for q in queries}
    # extra per-category metrics (P@10, MRR@10, nDCG@5) and material-type micro recall, same metric code
    per = {}
    for r in runs:
        q = qmeta[r['query_id']]
        if q['answerability'] == 'answerable':
            per[r['query_id']] = M.query_metrics(r['ranked_ids'], judg.get(r['query_id'], {}))
    for cat, row in ev['by_category'].items():
        sub = {x: per[x] for x in per if qmeta[x]['category'] == cat}
        agg = M.aggregate(sub)['metrics']
        row.update({k: agg[k]['value'] for k in ('precision@10', 'mrr@10', 'ndcg@5', 'hit_rate@10')})
    ev['material_recall@10'] = material_recall(runs, judg, queries)
    ev['per_query_full'] = {x: {k: per[x][k] for k in ('ndcg@10', 'recall@10', 'precision@10', 'mrr@10',
                                                        'hit_rate@10', 'ndcg@5')} for x in per}
    return ev


def material_type(doc_id):
    return 'quran' if doc_id.startswith('quran:') else 'hadith' if doc_id.startswith('hadith:') else 'fatwa'


def material_recall(runs, judg, queries):
    """Micro recall@10 by material type over the answerable queries (known relevant = grade >= 2)."""
    qmeta = {q['query_id']: q for q in queries}
    rel, hit = collections.Counter(), collections.Counter()
    for r in runs:
        if qmeta[r['query_id']]['answerability'] != 'answerable':
            continue
        j = judg.get(r['query_id'], {})
        top = set(r['ranked_ids'][:10])
        for d, g in j.items():
            if g >= 2:
                t = material_type(d)
                rel[t] += 1
                hit[t] += d in top
    return {t: {'relevant': rel[t], 'found': hit[t], 'recall': round(hit[t] / rel[t], 4) if rel[t] else None}
            for t in sorted(rel)}


def judgments_info(path, label):
    return {'label': label, 'path': str(path), 'sha256': sha256_file(path)}
