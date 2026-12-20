"""knowledge.db: schema, row <-> canonical document mapping, writes used by the release pipeline,
the canonical JSONL -> SQLite builder, and the release database validator."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from basira_canonical.hashing import canonical_json, content_hash, sha256_file, text_hash
from basira_canonical.builtin_types import default_registry
from basira_canonical.validation import validate_document, SCHEMA_VERSION as CANONICAL_SCHEMA

from .errors import KnowledgeUnavailable, ReleaseError
from .search import search_text, search_title

KNOWLEDGE_SCHEMA = 'basira-knowledge-1'
SCHEMA_SQL = Path(__file__).with_name('schema.sql')
DOC_COLUMNS = ('doc_rowid', 'document_id', 'material_type', 'title', 'text', 'source_id', 'source_key',
               'reference', 'original_url', 'language', 'text_hash', 'content_hash', 'metadata', 'enabled',
               'schema_version', 'hash_specs', 'identity_method', 'identity_status', 'legacy',
               'created_release', 'updated_release')


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def connect_readonly(path):
    """Read-only, immutable connection: the engine can never write to a release database."""
    path = Path(path)
    if not path.is_file():
        raise KnowledgeUnavailable(f'Release database missing: {path.name}')
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro&immutable=1', uri=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=1')
    return db


def connect_writable(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA journal_mode=DELETE')
    db.execute('PRAGMA foreign_keys=ON')
    return db


def jdump(value):
    return canonical_json(value)


# ---------------------------------------------------------------- row <-> document

def row_to_document(row):
    """Rebuild the canonical (basira-canonical-1) document from a documents row."""
    ident_status = row['identity_status']
    return {'schema_version': row['schema_version'], 'document_id': row['document_id'],
            'material_type': row['material_type'], 'title': row['title'], 'text': row['text'],
            'source_id': row['source_id'], 'source_key': row['source_key'], 'reference': row['reference'],
            'original_url': row['original_url'], 'language': row['language'], 'text_hash': row['text_hash'],
            'content_hash': row['content_hash'], 'metadata': json.loads(row['metadata']),
            'enabled': bool(row['enabled']), 'hash_specs': json.loads(row['hash_specs']),
            'identity': {'method': row['identity_method'], 'status': ident_status},
            'legacy': json.loads(row['legacy']) if row['legacy'] is not None else None}


def is_intact(row, metadata=None):
    """Integrity of a stored row: text_hash matches the text and content_hash matches the content."""
    doc = {k: row[k] for k in ('document_id', 'material_type', 'title', 'text_hash', 'source_id', 'source_key',
                                'reference', 'original_url', 'language')}
    doc['metadata'] = json.loads(row['metadata']) if metadata is None else metadata
    return text_hash(row['text']) == row['text_hash'] and content_hash(doc) == row['content_hash']


def _grade_rows(document_id, metadata):
    for pos, g in enumerate(metadata.get('grades') or []):
        yield (g['grade_id'], document_id, pos, g['entry_method'], g['status'], g['grade'], g['original_grade'],
               g['upstream_category'], g['scholar'], g['source'], g['reference'], g['recorded_at'],
               g['recorded_by'], g['supersedes'], jdump(g))


def insert_document(db, doc, release_id, doc_rowid=None):
    """Insert a validated canonical document, its grade projection and its search row."""
    if doc_rowid is None:
        doc_rowid = db.execute('SELECT coalesce(max(doc_rowid),0)+1 FROM documents').fetchone()[0]
    db.execute(f'INSERT INTO documents({",".join(DOC_COLUMNS)}) VALUES({",".join("?" * len(DOC_COLUMNS))})', (
        doc_rowid, doc['document_id'], doc['material_type'], doc['title'], doc['text'], doc['source_id'],
        doc['source_key'], doc['reference'], doc['original_url'], doc['language'], doc['text_hash'],
        doc['content_hash'], jdump(doc['metadata']), int(doc['enabled']), doc['schema_version'],
        jdump(doc['hash_specs']), doc['identity']['method'], doc['identity']['status'],
        jdump(doc['legacy']) if doc['legacy'] is not None else None, release_id, release_id))
    db.executemany('INSERT INTO hadith_grades VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   list(_grade_rows(doc['document_id'], doc['metadata'])))
    db.execute('INSERT INTO search_index(rowid,document_id,title,text) VALUES(?,?,?,?)',
               (doc_rowid, doc['document_id'], search_title(doc['title']), search_text(doc['text'])))
    return doc_rowid


def update_document(db, old_row, doc, release_id):
    """Update an existing document in place (same document_id, same doc_rowid).
    Returns True when the search row had to be rebuilt (title or text changed)."""
    did = old_row['document_id']
    assert doc['document_id'] == did
    db.execute('UPDATE documents SET title=?,text=?,reference=?,original_url=?,language=?,text_hash=?,'
               'content_hash=?,metadata=?,enabled=?,updated_release=? WHERE document_id=?',
               (doc['title'], doc['text'], doc['reference'], doc['original_url'], doc['language'], doc['text_hash'],
                doc['content_hash'], jdump(doc['metadata']), int(doc['enabled']), release_id, did))
    db.execute('DELETE FROM hadith_grades WHERE document_id=?', (did,))
    db.executemany('INSERT INTO hadith_grades VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   list(_grade_rows(did, doc['metadata'])))
    reindex = doc['title'] != old_row['title'] or doc['text'] != old_row['text']
    if reindex:   # only this document's search row is touched
        db.execute('DELETE FROM search_index WHERE rowid=?', (old_row['doc_rowid'],))
        db.execute('INSERT INTO search_index(rowid,document_id,title,text) VALUES(?,?,?,?)',
                   (old_row['doc_rowid'], did, search_title(doc['title']), search_text(doc['text'])))
    return reindex


def set_enabled(db, document_id, enabled, release_id):
    db.execute('UPDATE documents SET enabled=?,updated_release=? WHERE document_id=?',
               (int(enabled), release_id, document_id))


def add_provenance(db, document_id, input_id, input_collection, legacy_id=None, batch_id=None):
    cur = db.execute('INSERT OR IGNORE INTO provenance VALUES(?,?,?,?,?)',
                     (document_id, input_id, input_collection, legacy_id, batch_id))
    return cur.rowcount


def add_identity(db, entry):
    db.execute('INSERT INTO identity_map VALUES(?,?,?,?,?,?)',
               (entry['migration_key'], entry['document_id'], entry.get('legacy_id'), entry['identity_method'],
                entry['identity_status'], jdump(entry)))


def get_info(db, key, default=None):
    row = db.execute('SELECT value FROM release_info WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_info(db, key, value):
    db.execute('INSERT OR REPLACE INTO release_info VALUES(?,?)', (key, jdump(value)))


def put_type(db, type_id, version, operational, origin, spec):
    db.execute('INSERT OR REPLACE INTO types VALUES(?,?,?,?,?)', (type_id, version, int(operational), origin, jdump(spec)))


def put_source(db, entry):
    db.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?)',
               (entry['source_id'], entry['name'], entry.get('url'), jdump(entry)))


def counts(db):
    by_type = {r[0]: {'total': r[1], 'enabled': r[2]} for r in db.execute(
        'SELECT material_type,count(*),sum(enabled) FROM documents GROUP BY material_type ORDER BY material_type')}
    return {'documents': db.execute('SELECT count(*) FROM documents').fetchone()[0],
            'enabled': db.execute('SELECT count(*) FROM documents WHERE enabled=1').fetchone()[0],
            'by_type': by_type,
            'provenance': db.execute('SELECT count(*) FROM provenance').fetchone()[0],
            'identity_map': db.execute('SELECT count(*) FROM identity_map').fetchone()[0],
            'uuid_identities': db.execute("SELECT count(*) FROM documents WHERE identity_method='uuid_fallback'").fetchone()[0],
            'hadith_grades': db.execute('SELECT count(*) FROM hadith_grades').fetchone()[0],
            'manual_grades': db.execute("SELECT count(*) FROM hadith_grades WHERE entry_method='manual'").fetchone()[0],
            'search_rows': db.execute('SELECT count(*) FROM search_index').fetchone()[0],
            'types': [r[0] for r in db.execute('SELECT type_id FROM types ORDER BY type_id')],
            'sources': [r[0] for r in db.execute('SELECT source_id FROM sources ORDER BY source_id')]}


# ---------------------------------------------------------------- registry stored in the release

def registry_from_db(db):
    """Builtin types keep their Python validators; declared types come from their stored JSON spec."""
    from .typespecs import typespec_from_json
    registry = default_registry()
    for row in db.execute('SELECT type_id, origin, spec FROM types'):
        if row['origin'] == 'declared':
            registry.register(typespec_from_json(json.loads(row['spec'])), replace=True)
    return registry


def operational_types(db):
    return tuple(r[0] for r in db.execute('SELECT type_id FROM types WHERE operational=1 ORDER BY type_id'))


def source_ids(db):
    return {r[0] for r in db.execute('SELECT source_id FROM sources')}


# ---------------------------------------------------------------- canonical JSONL -> knowledge.db

def build_from_canonical(canonical_dir, out_path, release_id, progress=None):
    """Build an initial release database from an approved canonical export (S1.2 format).
    Every document is re-validated with basira_canonical before it is written."""
    canonical_dir, out_path = Path(canonical_dir), Path(out_path)
    if out_path.exists():
        raise ReleaseError(f'{out_path} already exists')
    sources = json.loads((canonical_dir / 'sources.json').read_text(encoding='utf-8'))['sources']
    context = json.loads((canonical_dir / 'snapshot_context.json').read_text(encoding='utf-8'))
    manifest_path = canonical_dir / 'export_manifest.json'
    registry = default_registry()
    db = connect_writable(out_path)
    try:
        db.executescript(SCHEMA_SQL.read_text(encoding='utf-8'))
        db.execute('BEGIN')
        for tid, spec in registry.describe().items():
            put_type(db, tid, spec['version'], spec['operational'], 'builtin', spec)
        for s in sources:
            put_source(db, s)
        ids = source_ids(db)
        errors, n = [], 0
        with open(canonical_dir / 'documents.jsonl', encoding='utf-8') as fh:
            for line in fh:
                doc = json.loads(line)
                issues = [i for i in validate_document(doc, registry, ids) if i.severity == 'error']
                if issues:
                    errors.append((doc.get('document_id'), [i.code for i in issues]))
                    continue
                rowid = doc['legacy']['legacy_rowid'] if doc['legacy'] else None
                insert_document(db, doc, release_id, rowid)
                n += 1
                if progress and n % 10000 == 0:
                    progress(f'documents {n}')
        if errors:
            raise ReleaseError(f'{len(errors)} canonical documents failed validation, first: {errors[:3]}')
        with open(canonical_dir / 'provenance.jsonl', encoding='utf-8') as fh:
            db.executemany('INSERT INTO provenance VALUES(?,?,?,?,NULL)',
                           ((p['document_id'], p['input_id'], p['input_collection'], p['legacy_id'])
                            for p in map(json.loads, fh)))
        with open(canonical_dir / 'identity_map.jsonl', encoding='utf-8') as fh:
            for e in map(json.loads, fh):
                add_identity(db, e)
        set_info(db, 'knowledge_schema', KNOWLEDGE_SCHEMA)
        set_info(db, 'canonical_schema', CANONICAL_SCHEMA)
        set_info(db, 'release_id', release_id)
        set_info(db, 'parent_release_id', None)
        set_info(db, 'created_at', utc_now())
        set_info(db, 'origin', {'kind': 'canonical_export', 'path_name': canonical_dir.name,
                                'export_manifest_sha256': sha256_file(manifest_path) if manifest_path.exists() else None,
                                'documents_sha256': sha256_file(canonical_dir / 'documents.jsonl'),
                                'snapshot': context.get('snapshot')})
        # Non-document S0 content kept verbatim (settings incl. the Tanzil notice, release events).
        set_info(db, 'legacy_settings', context.get('settings'))
        set_info(db, 'legacy_release_events', context.get('release_events'))
        set_info(db, 'search_index_rule', {'title': 'search.search_title = normalize(title)',
                                           'text': 'search.search_text = normalize(text)+" "+normalize(text.replace("\\u0670","ا"))',
                                           'tokenizer': 'unicode61', 'bm25_weights': [0, 7, 1],
                                           'rowid': 'documents.doc_rowid (= S0 rowid for migrated documents)'})
        db.execute('COMMIT')
        db.execute("INSERT INTO search_index(search_index) VALUES('optimize')")   # as E0 build_prototype.py
        return counts(db)
    except BaseException:
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.close()


# ---------------------------------------------------------------- release validation

def validate_release_db(db, check_ids=None, full_hash_check=False):
    """Checks run before a release may be activated. Raises ReleaseError on any failure.
    check_ids: documents whose hashes / canonical validity are re-verified (changed documents);
    full_hash_check: verify every document (used for the initial build and the integrity report)."""
    report = {}
    ic = [r[0] for r in db.execute('PRAGMA integrity_check')]
    report['sqlite_integrity_check'] = ic[0] if ic == ['ok'] else ic[:5]
    try:
        db.execute("INSERT INTO search_index(search_index, rank) VALUES('integrity-check', 1)")
        report['fts5_integrity_check'] = 'ok'
    except sqlite3.DatabaseError as exc:
        report['fts5_integrity_check'] = str(exc)
    q = lambda sql: db.execute(sql).fetchone()[0]
    report['documents'] = q('SELECT count(*) FROM documents')
    report['search_rows'] = q('SELECT count(*) FROM search_index')
    report['search_rows_without_document'] = q(
        'SELECT count(*) FROM search_index s LEFT JOIN documents d ON d.doc_rowid=s.rowid WHERE d.doc_rowid IS NULL')
    report['search_id_mismatch'] = q(
        'SELECT count(*) FROM search_index s JOIN documents d ON d.doc_rowid=s.rowid WHERE s.document_id<>d.document_id')
    report['orphan_provenance'] = q(
        'SELECT count(*) FROM provenance p LEFT JOIN documents d USING(document_id) WHERE d.document_id IS NULL')
    report['documents_without_provenance'] = q(
        'SELECT count(*) FROM documents d WHERE NOT EXISTS (SELECT 1 FROM provenance p WHERE p.document_id=d.document_id)')
    report['documents_without_identity'] = q(
        'SELECT count(*) FROM documents d WHERE NOT EXISTS (SELECT 1 FROM identity_map m WHERE m.document_id=d.document_id)')
    report['orphan_identity'] = q(
        'SELECT count(*) FROM identity_map m LEFT JOIN documents d USING(document_id) WHERE d.document_id IS NULL')
    report['orphan_grades'] = q(
        'SELECT count(*) FROM hadith_grades g LEFT JOIN documents d USING(document_id) WHERE d.document_id IS NULL')
    report['unknown_types'] = q('SELECT count(*) FROM documents WHERE material_type NOT IN (SELECT type_id FROM types)')
    report['unknown_sources'] = q('SELECT count(*) FROM documents WHERE source_id NOT IN (SELECT source_id FROM sources)')
    report['foreign_key_violations'] = len(db.execute('PRAGMA foreign_key_check').fetchall())
    registry, ids = registry_from_db(db), source_ids(db)
    where, params = '', ()
    if not full_hash_check:
        check_ids = sorted(set(check_ids or ()))
        where = ' WHERE document_id IN (SELECT value FROM json_each(?))'
        params = (json.dumps(check_ids),)
    bad_hash, invalid, grade_mismatch, checked = [], [], [], 0
    for row in db.execute('SELECT * FROM documents' + where, params):
        checked += 1
        doc = row_to_document(row)
        if text_hash(doc['text']) != doc['text_hash'] or content_hash(doc) != doc['content_hash']:
            bad_hash.append(doc['document_id'])
        errs = [i.code for i in validate_document(doc, registry, ids) if i.severity == 'error']
        if errs:
            invalid.append((doc['document_id'], errs))
        projected = [json.loads(r[0]) for r in db.execute(
            'SELECT record FROM hadith_grades WHERE document_id=? ORDER BY position', (doc['document_id'],))]
        if projected != (doc['metadata'].get('grades') or []):
            grade_mismatch.append(doc['document_id'])
    report.update(documents_checked=checked, hash_failures=len(bad_hash), validation_failures=len(invalid),
                  grade_projection_mismatches=len(grade_mismatch))
    if invalid:
        report['validation_failure_examples'] = invalid[:5]
    zero = ('search_rows_without_document', 'search_id_mismatch', 'orphan_provenance', 'documents_without_provenance',
            'documents_without_identity', 'orphan_identity', 'orphan_grades', 'unknown_types', 'unknown_sources',
            'foreign_key_violations', 'hash_failures', 'validation_failures', 'grade_projection_mismatches')
    failed = [k for k in zero if report[k]]
    if report['sqlite_integrity_check'] != 'ok':
        failed.append('sqlite_integrity_check')
    if report['fts5_integrity_check'] != 'ok':
        failed.append('fts5_integrity_check')
    if report['search_rows'] != report['documents']:
        failed.append('search_rows!=documents')
    report['status'] = 'failed' if failed else 'passed'
    report['failed_checks'] = failed
    if failed:
        raise ReleaseError(f'Release validation failed: {failed}', code='release_invalid')
    return report
