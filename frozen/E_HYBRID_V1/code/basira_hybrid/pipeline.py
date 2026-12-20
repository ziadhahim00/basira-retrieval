"""Hybrid decision logic shared by the offline experiment runner (cached candidate lists) and the online engine.

  route -> (lexical / semantic candidates) -> candidate union + fusion -> reference protection -> optional abstention

Inputs are retrieval-time objects only: the lexical adapter result (strategy, reference status, n_groups, and_rows,
ordered candidates with coverage and bm25) and the semantic adapter result (ordered candidates with cosine scores).
Evaluation labels (category, answer status, graded relevance) never enter this module.
"""
from .fusion import fuse

RESOLVED = ('exact_reference', 'exact_reference_plus_lexical')
FAILED = ('reference_not_found', 'reference_ambiguous')

DEFAULTS = {'lexical': 'D', 'fusion': 'rrf', 'k': 60, 'wL': 0.5, 'wS': 0.5, 'depth_L': 20, 'depth_S': 20,
            'reference': 'R0', 'routing': 'Q1', 'abstain': None}


def full(cfg):
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg or {}).items() if v is not None or k == 'abstain'})
    return out


def reference_state(lex):
    s = lex['strategy']
    return 'resolved' if s in RESOLVED else 'failed' if s in FAILED else None


def route(lex, cfg):
    """'reference_failed' | 'lexical_only' | 'hybrid'. Uses only frozen-engine retrieval signals."""
    cfg = full(cfg)
    ref = reference_state(lex)
    if ref == 'failed' and cfg['reference'] in ('R1', 'R2'):
        return 'reference_failed'
    if ref == 'resolved' and (cfg['reference'] == 'R2' or cfg['routing'] in ('Q2', 'Q3a', 'Q3b')):
        return 'lexical_only'
    c = lex['candidates']
    n = lex.get('n_groups') or 0
    if cfg['routing'] == 'Q3a' and ref is None and n >= 3 and len(c) >= 3 and all(x['coverage'] == n for x in c[:3]):
        return 'lexical_only'
    if cfg['routing'] == 'Q3b' and ref is None and n and (lex.get('and_rows') or 0) >= 5 and c and c[0]['coverage'] == n:
        return 'lexical_only'
    return 'hybrid'


def abstention_signals(lex, sem):
    c = lex['candidates']
    n = lex.get('n_groups') or 0
    top3 = [x['coverage'] or 0 for x in c[:3]]
    sig = {'n_groups': n, 'top3_max_coverage': (max(top3) / n) if (top3 and n) else 0.0,
           'lexical_candidates': len(c), 'semantic_invoked': sem is not None}
    if sem is not None:
        s = sem['candidates']
        sig['agreement_top10'] = len({x['document_id'] for x in c[:10]} & {x['document_id'] for x in s[:10]})
        sig['semantic_top1'] = s[0]['score'] if s else None
        sig['semantic_margin_1_10'] = (s[0]['score'] - s[min(9, len(s) - 1)]['score']) if s else None
    return sig


def should_abstain(rule, sig):
    if not rule or rule == 'A0':          # A0 = abstention disabled
        return False
    a1 = sig['top3_max_coverage'] < 0.5
    if not sig['semantic_invoked']:          # rules that need semantic signals fall back to A1 when it did not run
        return a1 if rule in ('A1', 'A2', 'A4') else False
    if rule == 'A1':
        return a1
    if rule == 'A2':
        return a1 and sig['agreement_top10'] == 0
    if rule == 'A3':
        return sig['agreement_top10'] == 0
    if rule == 'A4':
        return a1 and sig['semantic_top1'] is not None and sig['semantic_top1'] < 0.87
    raise ValueError(rule)


def decide(lex, sem, cfg):
    """Return the ordered (not yet budgeted) list of entries plus status, route and signals.
    `sem` may be None when the route does not need the semantic engine."""
    cfg = full(cfg)
    ref = reference_state(lex)
    r = route(lex, cfg)
    out = {'route': r, 'reference_state': ref, 'semantic_invoked': sem is not None, 'abstained': False,
           'reference_protection': None}
    if r == 'reference_failed':
        return dict(out, order=[], status=lex['strategy'], signals={})
    if r == 'lexical_only':
        order = [{'document_id': c['document_id'], 'lexical_rank': c['rank'], 'semantic_rank': None,
                  'lexical_score': c.get('bm25'), 'lexical_coverage': c.get('coverage'), 'semantic_score': None,
                  'fusion_score': None, 'material_type': c.get('material_type')} for c in lex['candidates']]
        status = lex['strategy']
    else:
        if sem is None:
            raise ValueError('hybrid route needs semantic candidates')
        L = lex['candidates'][:cfg['depth_L']]
        S = sem['candidates'][:cfg['depth_S']]
        order = fuse(L, S, cfg, lex.get('n_groups'))
        status = 'hybrid_fused'
        if ref == 'resolved' and cfg['reference'] == 'R1':
            target = lex['candidates'][0]
            assert target.get('is_reference_target'), 'resolved reference must be the first lexical candidate'
            t = next((e for e in order if e['document_id'] == target['document_id']), None)
            if t is None:      # target not in the fused candidates (cannot happen: it is lexical rank 1)
                t = {'document_id': target['document_id'], 'lexical_rank': 1, 'semantic_rank': None,
                     'fusion_score': None, 'material_type': target.get('material_type')}
            order = [t] + [e for e in order if e['document_id'] != target['document_id']]
            out['reference_protection'] = 'target_pinned_rank1'
            status = 'exact_reference_plus_hybrid'
    sig = abstention_signals(lex, sem)
    if cfg['abstain'] and ref != 'resolved' and order and should_abstain(cfg['abstain'], sig):
        return dict(out, order=[], status='abstained', abstained=True, signals=sig)
    return dict(out, order=order, status=status, signals=sig)
