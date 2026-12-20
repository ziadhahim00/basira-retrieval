"""Sprint 4 experimental retrieval engine (development copy). E0-unified is NOT modified: this module imports its
unchanged helpers (normalize, is_intact, connect_readonly) from the frozen code and re-implements only the retrieval
core with explicit, documented configuration switches. With the E0 configuration it must return exactly E0's
ranking (checked by tests/test_equivalence.py against the frozen baseline raw results).

Configuration keys (see experiment_configs.json):
  weights         [title, text]       FTS5 bm25 column weights (E0: [7, 1])
  type_boost      {type: factor}      material-type factor applied INSIDE the SQL ORDER BY, so it changes which 120
                                      candidates are selected as well as the final order. FTS5 bm25() is negative
                                      (lower = better); score*factor with factor > 1 makes it more negative = better,
                                      so the factor scales the magnitude of relevance. The value stays on one scale
                                      because every candidate comes from the same MATCH expression.
  stopwords       e0 | conservative | extended | none
  strategy        A (E0: AND, OR only if AND is empty) | B (OR replaces AND when AND has < b_threshold rows)
                  | C (AND rows first, then OR rows not already present) | D (AND ∪ OR pool, ordered by query-term
                  coverage, then by bm25 of the SAME OR expression for every pooled document)
  reference       e0 (whole query "s:a") | e4 (reference.py rules); reference_fill: after a resolved reference,
                  add lexical results (False = E0 behaviour: the target only)
  abstain         null | {"rule": ..., "threshold": ...}  (E6, uses only retrieval-time signals)
"""
import json
import re
import time
from dataclasses import dataclass

from basira import knowledge as K
from basira.search import normalize

from . import reference as R

E0_STOPWORDS = frozenset({'ما', 'هل', 'كيف', 'عن', 'في', 'من', 'على', 'الى', 'هو', 'هي', 'هذا', 'هذه', 'حكم',
                          'اريد', 'اذكر', 'اعطني', 'يقول', 'قال'})
# Finding (Sprint 4): E0 compares stopwords with NORMALISED query tokens, and normalize() turns ى into ي, so the E0
# entries 'على' and 'الى' never match ('علي' / 'الي'). E0 therefore removes 16 words, not 18. 'e0' keeps that exact
# behaviour (frozen baseline); the variants below use normalised spellings.
E0_NORMALIZED_STOPWORDS = (E0_STOPWORDS - {'على', 'الى'}) | {'علي', 'الي'}
# Conservative: only pure function words (particles, prepositions, pronouns, demonstratives) of the E0 list.
# Request verbs and content-bearing words (حكم, يقول, قال, اريد, اذكر, اعطني) stay as search terms.
CONSERVATIVE_STOPWORDS = frozenset({'ما', 'هل', 'كيف', 'عن', 'في', 'من', 'علي', 'الي', 'هو', 'هي', 'هذا', 'هذه'})
# Extended: normalised E0 list + interrogatives of the same class as ما/هل/كيف, and particles, conjunctions,
# pronouns and relative pronouns that are among the most frequent tokens of the knowledge base
# (analysis/stopword_frequency.json). Negations (لا ليس لم لن غير), conditionals and temporal words that change the
# question (اذا قبل بعد عند) and quantifiers (كل) are deliberately NOT included. Chosen without looking at the queries.
EXTENDED_STOPWORDS = E0_NORMALIZED_STOPWORDS | frozenset({'ماذا', 'متي', 'لماذا', 'اين', 'ان', 'او', 'مع', 'الذي',
                                                          'التي', 'ثم', 'انه', 'كان', 'ذلك', 'تلك', 'له', 'به',
                                                          'فيه', 'قد'})
STOPWORD_SETS = {'e0': E0_STOPWORDS, 'e0_normalized': E0_NORMALIZED_STOPWORDS, 'conservative': CONSERVATIVE_STOPWORDS, 'extended': EXTENDED_STOPWORDS,
                 'none': frozenset()}
MAX_TERMS = 20
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
_E0_REFERENCE = re.compile(r'(\d{1,3})\s*[:/]\s*(\d{1,3})')

DEFAULT = {'weights': [7, 1], 'type_boost': {}, 'stopwords': 'e0', 'strategy': 'A', 'b_threshold': 5,
           'reference': 'e0', 'reference_fill': False, 'abstain': None, 'candidate_limit': 120,
           'character_budget': 36000}


def full_config(cfg):
    out = dict(DEFAULT)
    out.update(cfg or {})
    return out


@dataclass
class Plan:
    normalized: str
    terms: tuple
    groups: tuple


def plan_query(query, stopwords):
    """E0 plan_query with a configurable stopword set (identical for 'e0')."""
    normalized = normalize(query).translate(_DIGITS).strip()
    words = list(dict.fromkeys(t for t in re.findall(r'\w+', normalized) if t not in stopwords))[:MAX_TERMS]
    if not words:   # safe behaviour kept from E0: if every word is a stopword, search all words
        words = list(dict.fromkeys(re.findall(r'\w+', normalized)))[:MAX_TERMS]
    groups = []
    for w in words:
        alternatives = [w]
        if len(w) > 3:
            base = w[2:] if w.startswith('ال') else w
            if len(base) >= 3:
                alternatives.extend([base, 'ال' + base, 'وال' + base, 'فال' + base])
        groups.append('(' + ' OR '.join('"' + x + '"' for x in dict.fromkeys(alternatives)) + ')')
    return Plan(normalized, tuple(words), tuple(groups))


class ExperimentalEngine:
    def __init__(self, db_path, cfg):
        self.cfg = full_config(cfg)
        self.db = K.connect_readonly(db_path)
        self.collections = R.Collections(self.db) if self.cfg['reference'] == 'e4' else None
        self.stopwords = STOPWORD_SETS[self.cfg['stopwords']]

    # ------------------------------------------------------------------ SQL helpers
    def _score_sql(self):
        t, x = self.cfg['weights']
        bm = f'bm25(search_index,0,{t},{x})'
        boost = {k: float(v) for k, v in (self.cfg['type_boost'] or {}).items() if float(v) != 1.0}
        if not boost:
            return bm, ()
        case = 'CASE d.material_type ' + ' '.join('WHEN ? THEN ?' for _ in boost) + ' ELSE 1.0 END'
        params = tuple(p for k, v in sorted(boost.items()) for p in (k, v))
        return f'{bm} * ({case})', params

    def _match(self, expr):
        score, sp = self._score_sql()
        sql = (f'SELECT d.*,{score} AS rank FROM search_index JOIN documents d ON d.doc_rowid=search_index.rowid '
               f'WHERE search_index MATCH ? AND d.enabled=1 ORDER BY rank LIMIT {int(self.cfg["candidate_limit"])}')
        return self.db.execute(sql, (*sp, expr)).fetchall()

    def _coverage(self, groups, rowids):
        cov = dict.fromkeys(rowids, 0)
        if not rowids:
            return cov
        ids = ','.join(str(int(r)) for r in rowids)
        for g in groups:
            for (rid,) in self.db.execute(f'SELECT rowid FROM search_index WHERE search_index MATCH ? AND rowid IN ({ids})',
                                          (g,)):
                cov[rid] += 1
        return cov

    def _rows_by_rowid(self, rowids):
        if not rowids:
            return {}
        ids = ','.join(str(int(r)) for r in rowids)
        return {r['doc_rowid']: r for r in self.db.execute(f'SELECT d.* FROM documents d WHERE d.doc_rowid IN ({ids})')}

    # ------------------------------------------------------------------ retrieval core
    def candidates(self, query):
        cfg = self.cfg
        info = {}
        if cfg['reference'] == 'e4':
            ref = R.detect(query, self.collections)
            if ref:
                info['reference'] = ref
                status, target = R.resolve(self.db, ref)
                info['reference_resolution'] = status
                if status != 'resolved':
                    info['reference_candidates'] = target
                    return 'reference_' + status, [], info
                rows = self.db.execute('SELECT d.* FROM documents d WHERE d.document_id=? AND d.enabled=1',
                                       (target,)).fetchall()
                if not cfg['reference_fill']:
                    return 'exact_reference', rows, info
                plan = plan_query(query, self.stopwords)
                extra = self._lexical(plan)[1] if plan.groups else []
                seen = {rows[0]['doc_rowid']}
                return 'exact_reference_plus_lexical', rows + [r for r in extra if r['doc_rowid'] not in seen], info
        else:
            m = _E0_REFERENCE.fullmatch(normalize(query).translate(_DIGITS).strip())
            if m:
                did = f'quran:{int(m[1])}:{int(m[2])}'
                rows = self.db.execute('SELECT d.* FROM documents d WHERE d.document_id=? AND d.enabled=1',
                                       (did,)).fetchall()
                return 'exact_reference', rows, info
        plan = plan_query(query, self.stopwords)
        if not plan.groups:
            return 'no_searchable_terms', [], info
        strategy, rows = self._lexical(plan)
        info['groups'] = len(plan.groups)
        return strategy, rows, info

    def _lexical(self, plan):
        cfg = self.cfg
        all_expr, any_expr = ' AND '.join(plan.groups), ' OR '.join(plan.groups)
        rows_and = self._match(all_expr)
        self._last_and_rows = len(rows_and)   # retrieval-time signal used by E6 (no qrels involved)
        s = cfg['strategy']
        if s == 'A':
            return ('lexical_all_terms', rows_and) if rows_and else ('lexical_any_term', self._match(any_expr))
        if s == 'B':
            if len(rows_and) >= cfg['b_threshold']:
                return 'lexical_all_terms', rows_and
            return 'lexical_any_term_b', self._match(any_expr)
        rows_or = self._match(any_expr)
        if s == 'C':
            seen = {r['doc_rowid'] for r in rows_and}
            merged = list(rows_and) + [r for r in rows_or if r['doc_rowid'] not in seen]
            return ('lexical_and_then_or' if rows_and else 'lexical_any_term'), merged
        if s == 'D':
            pool = list(dict.fromkeys([r['doc_rowid'] for r in rows_and] + [r['doc_rowid'] for r in rows_or]))
            cov = self._coverage(plan.groups, pool)
            score, sp = self._score_sql()
            ids = ','.join(str(int(r)) for r in pool)
            scores = {rid: sc for rid, sc in self.db.execute(
                f'SELECT search_index.rowid,{score} FROM search_index JOIN documents d ON d.doc_rowid=search_index.rowid '
                f'WHERE search_index MATCH ? AND search_index.rowid IN ({ids})', (*sp, any_expr))} if pool else {}
            order = sorted(pool, key=lambda r: (-cov[r], scores[r], r))
            byid = {r['doc_rowid']: r for r in list(rows_and) + list(rows_or)}
            return 'lexical_coverage_ranked', [byid[r] for r in order]
        raise ValueError(f'unknown strategy {s}')

    def search(self, query, top_k=20):
        t0 = time.perf_counter_ns()
        strategy, rows, info = self.candidates(query)
        selected, used = [], 0
        for row in rows:
            meta = json.loads(row['metadata'])
            if not K.is_intact(row, meta):
                continue
            if used + len(row['text']) > self.cfg['character_budget']:
                continue
            used += len(row['text'])
            selected.append(row)
            if len(selected) >= top_k:
                break
        abstained, signals = False, {}
        if self.cfg['abstain'] and selected and not strategy.startswith('exact_reference'):
            plan = plan_query(query, self.stopwords)
            cov = self._coverage(plan.groups, [r['doc_rowid'] for r in selected[:3]])
            n = max(1, len(plan.groups))
            signals = {'groups': len(plan.groups), 'top1_coverage': cov[selected[0]['doc_rowid']] / n,
                       'top3_max_coverage': max(cov.values()) / n, 'strategy': strategy,
                       'and_empty': getattr(self, '_last_and_rows', 1) == 0}
            abstained = should_abstain(self.cfg['abstain'], signals)
        ms = (time.perf_counter_ns() - t0) / 1e6
        if abstained:
            selected = []
        return {'ranked_ids': [r['document_id'] for r in selected],
                'material_types': [r['material_type'] for r in selected], 'strategy': strategy,
                'status': 'evidence_available' if selected else ('abstained' if abstained else 'no_evidence'),
                'abstained': abstained, 'signals': signals, 'info': info, 'latency_ms': round(ms, 3)}


def should_abstain(rule, s):
    """E6 rules: only retrieval-time signals; no qrels, no answerability, no query-specific words."""
    kind, th = rule['rule'], float(rule['threshold'])
    # "fallback" = the all-terms (AND) query returned nothing, so only OR evidence exists. Defined on the AND result
    # itself so that it means the same thing under strategy A and strategy D (D never reports 'lexical_any_term').
    fallback = bool(s.get('and_empty'))
    if kind == 'fallback_and_top1_coverage':      # AND was empty AND the best document covers few query terms
        return fallback and s['top1_coverage'] < th
    if kind == 'top3_max_coverage':              # no document among the first three covers enough query terms
        return s['top3_max_coverage'] < th
    raise ValueError(kind)
