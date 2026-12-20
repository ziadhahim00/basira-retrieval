"""Experimental hybrid retrieval engine (Sprint 6). Not installed as the production engine.

  User query -> reference and routing checks -> lexical / semantic retrieval -> candidate union -> rank fusion
  -> reference protection -> optional abstention -> evidence validation -> final top-K

Both reference engines are used through their frozen code (see adapters.py). The semantic model and index are loaded
once per process and kept in memory. Execution is sequential.

Failure behaviour
  * The semantic index refuses a knowledge release whose content fingerprint differs from the one it was built for
    (frozen check, never bypassed). Engine construction then fails, unless `lexical_fallback=True`.
  * With `lexical_fallback=True`, any semantic failure (refused index, model error) gives the frozen lexical result
    with status `lexical_fallback_semantic_unavailable` and `hybrid=False`. It is never reported as hybrid retrieval.
"""
import time

from . import paths, pipeline, evidence
from .adapters import LexicalAdapter, SemanticAdapter

# Recommended experimental configuration (HY9, see P01_SPRINT_06_FINAL_REPORT.md): WRRF k=60, wL=0.6 / wS=0.4,
# candidate depth 50/50, reference routing R2 (resolved reference -> lexical engine only), strategy D, no abstention.
HY9 = {'lexical': 'D', 'fusion': 'wrrf', 'k': 60, 'wL': 0.6, 'wS': 0.4, 'depth_L': 50, 'depth_S': 50,
       'reference': 'R2', 'routing': 'Q2', 'abstain': None}


class HybridEngine:
    def __init__(self, db_path=None, cfg=None, semantic=None, lexical_fallback=False, load_semantic=True):
        self.cfg = pipeline.full(cfg or HY9)
        self.db_path = str(db_path or paths.DB)
        t0 = time.perf_counter()
        self.lexical = LexicalAdapter(self.db_path, self.cfg['lexical'])
        t1 = time.perf_counter()
        self.lexical_fallback = lexical_fallback
        self.semantic, self.semantic_error = semantic, None
        if self.semantic is None and load_semantic:
            try:
                self.semantic = SemanticAdapter(self.db_path)
            except Exception as e:          # noqa: BLE001 -- reported, never hidden
                if not lexical_fallback:
                    raise
                self.semantic_error = f'{type(e).__name__}: {e}'
        self.cold_start = {'lexical_open_s': t1 - t0, 'total_s': time.perf_counter() - t0,
                           **(getattr(self.semantic, 'cold_start', {}) or {})}
        self.con = self.lexical.db
        self._needs_scores = (self.cfg['fusion'].startswith('score') or self.cfg['routing'] in ('Q3a', 'Q3b')
                              or bool(self.cfg['abstain'] and self.cfg['abstain'] != 'A0'))

    def search(self, query, top_k=20, types=None, with_text=False):
        tm = {}
        t0 = time.perf_counter()
        ref, status, _ = self.lexical.detect_reference(query)
        tm['reference_check_ms'] = (time.perf_counter() - t0) * 1000
        lex = self.lexical.candidates(query, max(self.cfg['depth_L'], 50), with_scores=self._needs_scores)
        tm['lexical_retrieval_ms'] = lex['timings_ms']['lexical_retrieval']
        tm['lexical_signals_ms'] = lex['timings_ms']['lexical_signals']
        t = time.perf_counter()
        r = pipeline.route(lex, self.cfg)
        tm['routing_ms'] = (time.perf_counter() - t) * 1000
        sem, fallback = None, False
        if r == 'hybrid':
            if self.semantic is None:
                if not self.lexical_fallback:
                    raise RuntimeError(f'semantic engine unavailable: {self.semantic_error}')
                fallback = True
            else:
                try:
                    st = {}
                    qv = self.semantic.encode(query, st)
                    sem = {'candidates': self.semantic.rank(qv, self.cfg['depth_S'], st)}
                    tm['query_embedding_ms'] = st.get('query_tokenization_ms', 0) + st.get('query_embedding_ms', 0)
                    tm['vector_search_ms'] = st.get('similarity_ms', 0)
                    tm['document_aggregation_ms'] = st.get('aggregation_ms', 0)
                except Exception as e:      # noqa: BLE001
                    if not self.lexical_fallback:
                        raise
                    self.semantic_error, fallback = f'{type(e).__name__}: {e}', True
        t = time.perf_counter()
        if fallback:
            d = _lexical_only(lex)
            d['status'] = 'lexical_fallback_semantic_unavailable'
        else:
            d = pipeline.decide(lex, sem, self.cfg)
        tm['fusion_protection_abstention_ms'] = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        res, log = evidence.finalize(self.con, d['order'], top_k=top_k, types=types, with_text=with_text)
        tm['evidence_validation_ms'] = (time.perf_counter() - t) * 1000
        tm['end_to_end_ms'] = (time.perf_counter() - t0) * 1000
        status = d['status'] if (res or d['status'] in ('abstained',) or d['status'].startswith('reference_')) \
            else 'no_evidence'
        return {'query': query, 'results': res, 'status': status, 'hybrid': d['route'] == 'hybrid' and not fallback,
                'route': d['route'], 'semantic_invoked': sem is not None, 'abstained': d['abstained'],
                'reference': {'detected': ref is not None, 'status': status if ref is None else
                              ('resolved' if d['reference_state'] == 'resolved' else lex['strategy']),
                              'protection': d.get('reference_protection') or ('lexical_route' if d['route'] == 'lexical_only' and ref else None)},
                'signals': d['signals'], 'evidence_log': log, 'timings_ms': tm,
                'semantic_error': self.semantic_error if fallback else None, 'config': self.cfg}


def _lexical_only(lex):
    """Frozen lexical order, used for the explicit lexical fallback (status set by the caller)."""
    return {'route': 'lexical_fallback', 'reference_state': pipeline.reference_state(lex), 'semantic_invoked': False,
            'abstained': False, 'reference_protection': None, 'signals': {},
            'order': [] if pipeline.reference_state(lex) == 'failed' else
            [{'document_id': c['document_id'], 'lexical_rank': c['rank'], 'semantic_rank': None, 'fusion_score': None,
              'lexical_score': c.get('bm25'), 'lexical_coverage': c.get('coverage'), 'semantic_score': None,
              'material_type': c.get('material_type')} for c in lex['candidates']]}
