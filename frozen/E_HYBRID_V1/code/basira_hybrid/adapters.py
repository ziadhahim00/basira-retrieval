"""Candidate retrieval adapters around the two FROZEN engines. The frozen code is imported and called, never edited.

LexicalAdapter
  Wraps basira_exp.engine.ExperimentalEngine (E_LEXICAL_V1 config: strategy D + E4 reference + fill). The adapter
  calls the frozen `candidates()` method, which returns the engine's FULL ordered candidate list (up to 120 rows per
  MATCH expression, i.e. up to ~240 pooled rows under D). The frozen `search()` then keeps the first 20 intact rows
  that fit the 36,000-character budget. The adapter:
    * applies the same integrity filter (is_intact) in the same order;
    * does NOT apply the character budget at candidate time (the budget is a constraint on FINAL evidence and is applied
      after fusion, by evidence.finalize);
    * cuts the list at the requested candidate depth (10, 20 or 50).
  For depth <= 20 the result equals the frozen engine's own ranking whenever the budget did not skip a row before the
  cut; tools/extract_candidates.py verifies this query by query and records every exception.
  Lexical signals attached to each candidate (all computed at retrieval time with the frozen engine's own SQL helpers):
    coverage  = number of query term groups the document matches (the primary D sort key)
    bm25      = FTS5 bm25 of the SAME OR expression (the secondary D sort key; negative, lower is better)
  For strategy C the bm25 values of AND rows and OR rows come from two different MATCH expressions and are not on
  one scale, so C is used with rank fusion only.

SemanticAdapter
  Wraps basira_sem.index.SemanticIndex (E_SEMANTIC_V1, loaded once with the model kept in memory). The query is
  encoded once; rank() returns the top-depth documents with max-chunk cosine scores.
"""
import json
import time

from . import paths

paths.setup_sys_path()

from basira import knowledge as K                                   # noqa: E402  (E0 helpers, unchanged)
from basira_exp import reference as R                               # noqa: E402  (frozen E_LEXICAL_V1)
from basira_exp.engine import ExperimentalEngine, plan_query, full_config   # noqa: E402

LEXICAL_V1_CONFIG = {'strategy': 'D', 'reference': 'e4', 'reference_fill': True}
LEXICAL_C_CONFIG = {'strategy': 'C', 'reference': 'e4', 'reference_fill': True}   # Sprint 4 "E5C"


class LexicalAdapter:
    def __init__(self, db_path, strategy='D'):
        cfg = LEXICAL_V1_CONFIG if strategy == 'D' else LEXICAL_C_CONFIG
        self.strategy = strategy
        self.engine = ExperimentalEngine(str(db_path), cfg)
        self.cfg = self.engine.cfg
        self.db = self.engine.db

    # -- frozen behaviour, used for baseline reproduction and as the HY0 path
    def search_frozen(self, query, top_k=20):
        return self.engine.search(query, top_k)

    def detect_reference(self, query):
        """Frozen E4 rules only: (ref or None, status, target_id). No guessing, no dev-set labels."""
        ref = R.detect(query, self.engine.collections)
        if not ref:
            return None, None, None
        status, target = R.resolve(self.db, ref)
        return ref, status, (target if status == 'resolved' else None)

    def candidates(self, query, depth, with_scores=True):
        """Ordered intact candidates (no character budget), cut at `depth`, plus retrieval-time signals."""
        t0 = time.perf_counter()
        strategy, rows, info = self.engine.candidates(query)
        t1 = time.perf_counter()
        out = []
        for row in rows:
            meta = json.loads(row['metadata'])
            if not K.is_intact(row, meta):
                continue
            out.append(row)
            if len(out) >= depth:
                break
        plan = plan_query(query, self.engine.stopwords)
        n_groups = len(plan.groups)
        cands = []
        ref_target = out[0]['document_id'] if strategy.startswith('exact_reference') and out else None
        cov, bm = {}, {}
        if with_scores and out and plan.groups:
            rowids = [r['doc_rowid'] for r in out]
            cov = self.engine._coverage(plan.groups, rowids)
            any_expr = ' OR '.join(plan.groups)
            score, sp = self.engine._score_sql()
            ids = ','.join(str(int(r)) for r in rowids)
            bm = {rid: sc for rid, sc in self.db.execute(
                f'SELECT search_index.rowid,{score} FROM search_index JOIN documents d ON d.doc_rowid=search_index.rowid '
                f'WHERE search_index MATCH ? AND search_index.rowid IN ({ids})', (*sp, any_expr))}
        for i, r in enumerate(out, 1):
            cands.append({'document_id': r['document_id'], 'rank': i, 'material_type': r['material_type'],
                          'doc_rowid': r['doc_rowid'], 'text_chars': len(r['text']),
                          'coverage': cov.get(r['doc_rowid']), 'bm25': bm.get(r['doc_rowid']),
                          'is_reference_target': r['document_id'] == ref_target})
        t2 = time.perf_counter()
        return {'strategy': strategy, 'info': _jsonable(info), 'n_groups': n_groups,
                'and_rows': getattr(self.engine, '_last_and_rows', None) if not strategy.startswith(('exact_', 'reference_')) else None,
                'pool_size': len(rows), 'candidates': cands,
                'timings_ms': {'lexical_retrieval': (t1 - t0) * 1000, 'lexical_signals': (t2 - t1) * 1000}}

    def coverage_of(self, query, doc_rowids):
        plan = plan_query(query, self.engine.stopwords)
        if not plan.groups:
            return {}, 0
        return self.engine._coverage(plan.groups, list(doc_rowids)), len(plan.groups)


class SemanticAdapter:
    def __init__(self, db_path, threads=None, encoder=None, verify='fast'):
        from basira_sem import kb, registry
        from basira_sem.encoder import HFEncoder
        from basira_sem.index import SemanticIndex
        import os
        os.environ.setdefault('HF_HOME', paths.HF_HOME)
        self.con = kb.open_ro(str(db_path))
        t0 = time.perf_counter()
        self.encoder = encoder or HFEncoder(registry.model('S1'), threads=threads or os.cpu_count())
        t1 = time.perf_counter()
        self.index = SemanticIndex(paths.INDEX_DIR, self.con, self.encoder, verify=verify)
        self.cold_start = {'model_load_s': t1 - t0, 'index_load_s': time.perf_counter() - t1}
        self.index_id = self.index.manifest['index_id']

    def encode(self, query, timings=None):
        return self.index.encode_query(query, timings)

    def rank(self, qv, depth, timings=None):
        res = self.index.rank(qv, k=depth, timings=timings)
        return [{'document_id': r['document_id'], 'rank': i, 'score': r['score'], 'material_type': r['material_type'],
                 'best_chunk': r['best_chunk'], 'best_chunk_index': r['best_chunk_index'], 'n_chunks': r['n_chunks']}
                for i, r in enumerate(res, 1)]


def _jsonable(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=str))
