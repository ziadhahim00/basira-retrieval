"""Read-only access to a Basira knowledge.db release.

The database is opened with mode=ro (and immutable=1 when requested). Nothing here writes to it.
`knowledge_fingerprint` is the compatibility key between a vector index and a release: a sha256 over every
document's (document_id, material_type, enabled, text_hash, sha256(title)) in doc_rowid order. Any change of
text, title, enabled status or document set changes it; metadata-only changes (hadith grades, provenance) do not.
"""
import hashlib
import json
import sqlite3
from pathlib import Path


def sha256_text(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def open_ro(db_path, immutable=True):
    p = Path(db_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f'knowledge.db not found: {p}')
    uri = f'file:{p}?mode=ro' + ('&immutable=1' if immutable else '')
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def release_info(con):
    out = {}
    for k, v in con.execute('SELECT key, value FROM release_info'):
        try:
            out[k] = json.loads(v)
        except ValueError:
            out[k] = v
    return out


def iter_documents(con, include_disabled=False):
    """Deterministic order: doc_rowid ascending."""
    q = ('SELECT doc_rowid, document_id, material_type, title, text, reference, source_id, text_hash, '
         'content_hash, enabled FROM documents')
    if not include_disabled:
        q += ' WHERE enabled=1'
    q += ' ORDER BY doc_rowid'
    for r in con.execute(q):
        yield dict(r)


def knowledge_fingerprint(con):
    h = hashlib.sha256()
    n = 0
    for r in con.execute('SELECT document_id, material_type, enabled, text_hash, title FROM documents '
                         'ORDER BY doc_rowid'):
        h.update('\x1f'.join([r['document_id'], r['material_type'], str(r['enabled']), r['text_hash'],
                              sha256_text(r['title'])]).encode('utf-8'))
        h.update(b'\x1e')
        n += 1
    return {'algorithm': 'sha256(document_id|material_type|enabled|text_hash|sha256(title)) by doc_rowid',
            'sha256': h.hexdigest(), 'documents': n}


def get_documents(con, ids):
    if not ids:
        return {}
    out = {}
    ids = list(ids)
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        q = ('SELECT document_id, material_type, title, text, reference, source_id, original_url, text_hash, '
             'content_hash, enabled, metadata FROM documents WHERE document_id IN (%s)' % ','.join('?' * len(part)))
        for r in con.execute(q, part):
            out[r['document_id']] = dict(r)
    return out


def enabled_ids(con):
    return {r[0] for r in con.execute('SELECT document_id FROM documents WHERE enabled=1')}
