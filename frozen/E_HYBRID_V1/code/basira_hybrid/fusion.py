"""Rank and score fusion. Pure functions on candidate lists; no I/O, no evaluation labels.

A candidate list is an ordered list of dicts with at least `document_id` and `rank` (1-based). Fusion is keyed on
`document_id` only; two different ids are never merged. A document missing from one list contributes 0 from it.
Ties are broken deterministically: fused score desc, best rank over the engines asc, lexical rank asc (absent last),
document_id asc.
"""
import math

INF = math.inf


def _check(lst, name):
    ids = [c['document_id'] for c in lst]
    if len(ids) != len(set(ids)):
        raise ValueError(f'duplicate document_id in {name} candidates')
    for i, c in enumerate(lst, 1):
        if c['rank'] != i:
            raise ValueError(f'{name} ranks must be 1..n in order')


def _order(entries):
    return sorted(entries.values(), key=lambda e: (-e['fusion_score'], min(e['lexical_rank'] or INF, e['semantic_rank'] or INF),
                                                   e['lexical_rank'] or INF, e['document_id']))


def _merge(lex, sem):
    _check(lex, 'lexical')
    _check(sem, 'semantic')
    out = {}
    for c in lex:
        out[c['document_id']] = {'document_id': c['document_id'], 'lexical_rank': c['rank'], 'semantic_rank': None,
                                 'lexical_score': c.get('bm25'), 'lexical_coverage': c.get('coverage'),
                                 'semantic_score': None, 'material_type': c.get('material_type')}
    for c in sem:
        e = out.setdefault(c['document_id'], {'document_id': c['document_id'], 'lexical_rank': None,
                                              'lexical_score': None, 'lexical_coverage': None,
                                              'material_type': c.get('material_type')})
        e['semantic_rank'] = c['rank']
        e['semantic_score'] = c.get('score')
        e['best_chunk_index'] = c.get('best_chunk_index')
    return out


def rrf(lex, sem, k=60, wL=1.0, wS=1.0):
    """Weighted RRF: wL/(k+rank_L) + wS/(k+rank_S). With wL = wS = 1 this is standard RRF."""
    if k < 0:
        raise ValueError('k must be >= 0')
    out = _merge(lex, sem)
    for e in out.values():
        e['fusion_score'] = (wL / (k + e['lexical_rank']) if e['lexical_rank'] else 0.0) + \
                            (wS / (k + e['semantic_rank']) if e['semantic_rank'] else 0.0)
    return _order(out)


def minmax(values):
    """Min-max to [0, 1]. Empty -> {}. All equal (incl. one value) -> 1.0 each. None values are left out."""
    vals = {k: v for k, v in values.items() if v is not None}
    if not vals:
        return {}
    lo, hi = min(vals.values()), max(vals.values())
    if hi == lo:
        return {k: 1.0 for k in vals}
    return {k: (v - lo) / (hi - lo) for k, v in vals.items()}


def lexical_raw_scores(lex, representation, n_groups):
    """'bm25': -bm25 of the shared OR expression (higher = better); 'cov': coverage fraction groups_matched / n_groups.
    A candidate without a score (a resolved reference target that does not match the query words) gets NO score;
    no artificial value is invented for it."""
    if representation == 'bm25':
        return {c['document_id']: (-c['bm25'] if c.get('bm25') is not None else None) for c in lex}
    if representation == 'cov':
        if not n_groups:
            return {c['document_id']: None for c in lex}
        return {c['document_id']: (c['coverage'] / n_groups if c.get('coverage') is not None else None) for c in lex}
    raise ValueError(representation)


def score_fusion(lex, sem, wL=0.5, wS=0.5, representation='bm25', n_groups=None):
    out = _merge(lex, sem)
    nl = minmax(lexical_raw_scores(lex, representation, n_groups))
    ns = minmax({c['document_id']: c.get('score') for c in sem})
    for d, e in out.items():
        e['norm_lexical'] = nl.get(d, 0.0)
        e['norm_semantic'] = ns.get(d, 0.0)
        e['fusion_score'] = wL * e['norm_lexical'] + wS * e['norm_semantic']
    # under 'cov', documents with equal fused score keep the D order through the tie-break (lexical rank)
    return _order(out)


def fuse(lex, sem, cfg, n_groups=None):
    f = cfg['fusion']
    if f in ('rrf', 'wrrf'):
        return rrf(lex, sem, k=cfg['k'], wL=cfg.get('wL', 0.5) if f == 'wrrf' else 1.0,
                   wS=cfg.get('wS', 0.5) if f == 'wrrf' else 1.0)
    if f in ('score_bm25', 'score_cov'):
        return score_fusion(lex, sem, cfg['wL'], cfg['wS'], f.split('_', 1)[1], n_groups)
    raise ValueError(f)
