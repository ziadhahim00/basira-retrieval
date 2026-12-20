"""Final evidence stage, applied AFTER fusion: validation, material-type filter, character budget, final top-K.

The rules are the frozen lexical engine's own: a row must exist, be enabled and pass E0 `is_intact` (text hash and
content hash); the 36,000-character budget skips a document that would exceed it and tries the next one; at most
top_k documents are kept. Original text, ids, references and hashes are returned untouched; fusion diagnostics are
added beside them and never written anywhere.
"""
import json

from . import paths

paths.setup_sys_path()
from basira import knowledge as K      # noqa: E402

BUDGET = 36000
TOP_K = 20


def fetch_rows(con, ids):
    if not ids:
        return {}
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = 'SELECT d.* FROM documents d WHERE d.document_id IN (%s)' % ','.join('?' * len(part))
        for r in con.execute(q, part):
            out[r['document_id']] = r
    return out


def finalize(con, order, top_k=TOP_K, budget=BUDGET, types=None, with_text=False):
    """Returns (results, log). log records invalid/disabled/filtered rows and budget skips (position in fused order)."""
    seen = set()
    rows = fetch_rows(con, [e['document_id'] for e in order[:max(top_k * 4, 80)]])
    results, used = [], 0
    log = {'invalid': [], 'disabled': [], 'type_filtered': [], 'budget_skips': [], 'budget_skips_before_10': 0}
    for pos, e in enumerate(order, 1):
        d = e['document_id']
        if d in seen:
            raise AssertionError(f'duplicate document id in fused order: {d}')
        seen.add(d)
        row = rows.get(d)
        if row is None:
            row = fetch_rows(con, [d]).get(d)
        if row is None or not K.is_intact(row, json.loads(row['metadata'])):
            log['invalid'].append(d)
            continue
        if not row['enabled']:
            log['disabled'].append(d)
            continue
        if types and row['material_type'] not in types:
            log['type_filtered'].append(d)
            continue
        n = len(row['text'])
        if used + n > budget:
            log['budget_skips'].append({'document_id': d, 'fused_position': pos, 'chars': n, 'kept_so_far': len(results)})
            if len(results) < 10:
                log['budget_skips_before_10'] += 1
            continue
        used += n
        item = dict(e, material_type=row['material_type'], reference=row['reference'], text_hash=row['text_hash'],
                    content_hash=row['content_hash'], source_id=row['source_id'], text_chars=n)
        if with_text:
            item.update(title=row['title'], text=row['text'], original_url=row['original_url'])
        results.append(item)
        if len(results) >= top_k:
            break
    log['chars_used'] = used
    return results, log
