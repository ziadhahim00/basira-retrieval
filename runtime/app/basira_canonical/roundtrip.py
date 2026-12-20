"""Round-trip reconstruction: rebuild a prototype-1 SQLite database from the canonical export only,
then (separately) compare it with S0 opened read-only.

The rebuild step reads nothing but the canonical files and the frozen indexing function
(basira_kb.core.normalize from the original archive, verified by SHA-256)."""
import argparse
import collections
import hashlib
import importlib.util
import json
import os
import sqlite3
import sys

from .hashing import canonical_json, legacy_content_hash, sha256_file, text_hash

FROZEN_CORE_SHA256 = '505596cfae29ad2c65d5b2fbf904e76ff87296e854b55f62f3265742c5e1e4d2'
ITEM_COLUMNS = ('id', 'material_type', 'title', 'source_id', 'source_name', 'origin_url', 'collection', 'reference',
                'text', 'text_hash', 'metadata', 'review_status', 'content_hash', 'enabled', 'revision')


def load_frozen_normalize(core_path):
    digest = sha256_file(core_path)
    if digest != FROZEN_CORE_SHA256:
        raise RuntimeError(f'core.py is not the frozen version: {digest}')
    spec = importlib.util.spec_from_file_location('frozen_basira_core', core_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.normalize


def _jsonl(path):
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def rebuild(canonical_dir, out_db, core_path):
    if os.path.exists(out_db):
        raise RuntimeError('output database already exists')
    normalize = load_frozen_normalize(core_path)
    with open(os.path.join(canonical_dir, 'snapshot_context.json'), encoding='utf-8') as fh:
        ctx = json.load(fh)
    db = sqlite3.connect(out_db)
    try:
        for obj in ctx['schema_sql']:
            if obj['type'] == 'table' and obj['name'].startswith('search_index_'):
                continue  # FTS5 shadow tables are created by the virtual table
            db.execute(obj['sql'])
        db.execute('PRAGMA foreign_keys=ON')
        with db:
            docs = sorted(_jsonl(os.path.join(canonical_dir, 'documents.jsonl')), key=lambda d: d['legacy']['legacy_rowid'])
            for d in docs:
                lg = d['legacy']
                cols = lg['columns']
                meta = lg['metadata_raw'] if lg['metadata_raw'] is not None else canonical_json(lg['metadata'])
                values = {'id': lg['legacy_id'], 'text': d['text'], 'metadata': meta,
                          'content_hash': lg['legacy_content_hash'], **cols}
                db.execute('INSERT INTO items(rowid,' + ','.join(ITEM_COLUMNS) + ') VALUES(?' + ',?' * len(ITEM_COLUMNS) + ')',
                           [lg['legacy_rowid']] + [values[c] for c in ITEM_COLUMNS])
                searchable = normalize(d['text']) + ' ' + normalize(d['text'].replace('\u0670', 'ا'))
                db.execute('INSERT INTO search_index VALUES(?,?,?)', (lg['legacy_id'], normalize(cols['title']), searchable))
            for p in _jsonl(os.path.join(canonical_dir, 'provenance.jsonl')):
                db.execute('INSERT INTO provenance VALUES(?,?,?)', (p['legacy_id'], p['input_id'], p['input_collection']))
            db.executemany('INSERT INTO settings VALUES(?,?)', sorted(ctx['settings'].items()))
            db.executemany('INSERT INTO release_events(id,at,basis,details) VALUES(?,?,?,?)',
                           [(e['id'], e['at'], e['basis'], e['details']) for e in ctx['release_events']])
        db.execute("INSERT INTO search_index(search_index) VALUES('optimize')")
        db.commit()
    finally:
        db.close()
    return {'documents': len(docs)}


def _ro(path):
    db = sqlite3.connect('file:' + os.path.abspath(path) + '?mode=ro&immutable=1', uri=True)
    db.execute('PRAGMA query_only=1')
    return db


def compare(rebuilt_db, s0_db, tanzil_txt=None):
    a, b = _ro(s0_db), _ro(rebuilt_db)
    out = collections.OrderedDict()
    try:
        count = lambda db, t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
        out['counts'] = {t: {'s0': count(a, t), 'rebuilt': count(b, t)}
                         for t in ('items', 'provenance', 'search_index', 'settings', 'release_events', 'receipts')}
        out['by_type'] = {'s0': dict(a.execute('SELECT material_type,count(*) FROM items GROUP BY 1')),
                          'rebuilt': dict(b.execute('SELECT material_type,count(*) FROM items GROUP BY 1'))}
        q = 'SELECT rowid,' + ','.join(ITEM_COLUMNS) + ' FROM items ORDER BY id'
        col_mism = collections.Counter()
        rows_equal = 0
        missing = 0
        brow = {r[1]: r for r in b.execute(q)}
        text_ok = legacy_ok = 0
        for r in a.execute(q):
            other = brow.pop(r[1], None)
            if other is None:
                missing += 1
                continue
            if r == other:
                rows_equal += 1
            for name, x, y in zip(('rowid',) + ITEM_COLUMNS, r, other):
                if x != y:
                    col_mism[name] += 1
            rec = dict(zip(('rowid',) + ITEM_COLUMNS, other))
            text_ok += text_hash(rec['text']) == rec['text_hash'] == r[10]
            fields = dict(rec, metadata=json.loads(rec['metadata']))
            legacy_ok += legacy_content_hash(fields) == rec['content_hash'] == r[13]
        out['items'] = {'rows_logically_equal': rows_equal, 'missing_in_rebuilt': missing, 'extra_in_rebuilt': len(brow),
                        'column_mismatches': dict(col_mism), 'text_hash_verified': text_ok,
                        'legacy_content_hash_verified': legacy_ok}
        prov = lambda db: collections.Counter(db.execute('SELECT item_id,input_id,input_collection FROM provenance'))
        pa, pb = prov(a), prov(b)
        out['provenance'] = {'equal_multiset': pa == pb, 'only_in_s0': sum((pa - pb).values()),
                             'only_in_rebuilt': sum((pb - pa).values()),
                             'orphans_in_rebuilt': b.execute('SELECT count(*) FROM provenance p LEFT JOIN items i ON i.id=p.item_id WHERE i.id IS NULL').fetchone()[0]}
        out['settings_equal'] = dict(a.execute('SELECT key,value FROM settings')) == dict(b.execute('SELECT key,value FROM settings'))
        ev = 'SELECT id,at,basis,details FROM release_events ORDER BY id'
        out['release_events_equal'] = a.execute(ev).fetchall() == b.execute(ev).fetchall()
        sch = "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name"
        out['schema_sql_equal'] = a.execute(sch).fetchall() == b.execute(sch).fetchall()
        fq = 'SELECT item_id,title,text FROM search_index'
        fa = {r[0]: r[1:] for r in a.execute(fq)}
        fb = {r[0]: r[1:] for r in b.execute(fq)}
        out['fts'] = {'rows_s0': len(fa), 'rows_rebuilt': len(fb), 'ids_equal': set(fa) == set(fb),
                      'logically_equal_rows': sum(1 for k, v in fa.items() if fb.get(k) == v),
                      'title_mismatch': sum(1 for k, v in fa.items() if k in fb and fb[k][0] != v[0]),
                      'text_mismatch': sum(1 for k, v in fa.items() if k in fb and fb[k][1] != v[1])}
        out['rebuilt_integrity_check'] = b.execute('PRAGMA integrity_check').fetchone()[0]
        out['rebuilt_foreign_key_violations'] = len(b.execute('PRAGMA foreign_key_check').fetchall())
        if tanzil_txt:
            verses = {}
            with open(tanzil_txt, encoding='utf-8-sig') as fh:
                for line in fh.read().splitlines():
                    if line and not line.startswith('#'):
                        s, ay, t = line.split('|', 2)
                        verses[f'quran:{s}:{ay}'] = t
            rq = dict(b.execute("SELECT id,text FROM items WHERE material_type='quran_text'"))
            out['quran_vs_tanzil'] = {'tanzil_sha256': sha256_file(tanzil_txt), 'verses_in_file': len(verses),
                                      'rebuilt_quran': len(rq),
                                      'exact_matches': sum(1 for k, v in rq.items() if verses.get(k) == v)}
    finally:
        a.close()
        b.close()
    c, it, f = out['counts'], out['items'], out['fts']
    out['passed'] = all([
        all(v['s0'] == v['rebuilt'] for v in c.values()), out['by_type']['s0'] == out['by_type']['rebuilt'],
        it['rows_logically_equal'] == c['items']['s0'], it['missing_in_rebuilt'] == 0, it['extra_in_rebuilt'] == 0,
        it['text_hash_verified'] == c['items']['s0'], it['legacy_content_hash_verified'] == c['items']['s0'],
        out['provenance']['equal_multiset'], out['provenance']['orphans_in_rebuilt'] == 0,
        out['settings_equal'], out['release_events_equal'], out['schema_sql_equal'],
        f['ids_equal'], f['logically_equal_rows'] == f['rows_s0'],
        out['rebuilt_integrity_check'] == 'ok', out['rebuilt_foreign_key_violations'] == 0,
        (not tanzil_txt) or out['quran_vs_tanzil']['exact_matches'] == out['quran_vs_tanzil']['verses_in_file'] == 6236,
    ])
    return out


def main(argv=None):
    p = argparse.ArgumentParser(prog='basira_canonical.roundtrip')
    p.add_argument('--canonical', required=True)
    p.add_argument('--out-db', required=True)
    p.add_argument('--frozen-core', required=True)
    p.add_argument('--s0', required=True, help='used only after the rebuild, for comparison')
    p.add_argument('--tanzil')
    p.add_argument('--report', required=True)
    a = p.parse_args(argv)
    built = rebuild(a.canonical, a.out_db, a.frozen_core)
    result = compare(a.out_db, a.s0, a.tanzil)
    result['rebuild'] = built
    result['rebuilt_db_sha256'] = sha256_file(a.out_db)
    result['s0_sha256'] = sha256_file(a.s0)
    result['note'] = 'SQLite file hashes are expected to differ (page layout, journal mode); equality is logical.'
    with open(a.report, 'w', encoding='utf-8') as fh:
        fh.write(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
