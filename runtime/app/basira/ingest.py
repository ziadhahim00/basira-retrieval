"""Ingestion pipeline:

  Source Adapter -> Canonical Records -> Schema Validation -> Identity Resolution -> Change Detection
  -> Staging / Quarantine -> SQLite Release (working copy) -> Index Update -> Validation -> Activation

Operations: INSERT, UPDATE, SKIP, DISABLE (explicit request only), REJECT (invalid), QUARANTINE
(needs a human: ambiguous or conflicting identity). Documents are never deleted, and a document
missing from a batch is left untouched.
"""
import json
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from basira_canonical.adapters.base import SourceAdapter, SourceRecord
from basira_canonical.export import build_document
from basira_canonical.hashing import content_hash, text_hash
from basira_canonical.validation import validate_document

from . import knowledge as K
from .errors import ContractError

OPERATIONS = ('INSERT', 'UPDATE', 'SKIP', 'DISABLE', 'REJECT', 'QUARANTINE')
RECORD_FIELDS = {'operation', 'document_id', 'natural_document_id', 'material_type', 'title', 'text', 'source_id',
                 'source_key', 'reference', 'original_url', 'language', 'metadata', 'enabled', 'provenance'}
UPDATABLE = ('title', 'text', 'reference', 'original_url', 'language', 'metadata')
REQUIRED_NEW = ('material_type', 'title', 'text', 'source_id', 'source_key', 'reference', 'language', 'metadata')


class JsonlBatchAdapter(SourceAdapter):
    """Source adapter for a JSONL batch: one canonical record (or disable request) per line.
    It only parses; identity, hashing, validation and change detection are shared below."""
    name = 'jsonl_batch'

    def __init__(self, path):
        self.path = Path(path)

    def sources(self):
        return []

    def iter_records(self):
        with open(self.path, encoding='utf-8') as fh:
            for n, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    value = {'__parse_error__': str(exc)}
                yield n, value

    def input_fingerprint(self):
        from basira_canonical.hashing import sha256_file
        return {'file': self.path.name, 'sha256': sha256_file(self.path)}


@dataclass
class Decision:
    line: int
    op: str
    reason: str
    document_id: Optional[str] = None
    record: dict = field(default_factory=dict)
    document: Optional[dict] = None          # candidate canonical document (INSERT / UPDATE)
    old_row: object = None
    identity: Optional[dict] = None          # new identity_map entry (INSERT)
    provenance: Optional[dict] = None
    errors: list = field(default_factory=list)
    reindex: bool = False

    def report(self):
        return {'line': self.line, 'operation': self.op, 'reason': self.reason, 'document_id': self.document_id,
                'reindex': self.reindex, 'errors': self.errors}


def _to_source_record(rec, migration_key, provenance):
    return SourceRecord(material_type=rec['material_type'], title=rec['title'], text=rec['text'],
                        source_id=rec['source_id'], source_key=rec['source_key'],
                        natural_document_id=rec.get('natural_document_id'), reference=rec['reference'],
                        original_url=rec.get('original_url'), language=rec['language'], metadata=rec['metadata'],
                        enabled=rec.get('enabled', True), migration_key=migration_key, provenance=[provenance])


def _merge_grades(old_meta, new_meta):
    """A source update replaces imported data; manual (owner) grades of the existing document are kept."""
    if 'grades' not in old_meta or not isinstance(new_meta.get('grades'), list):
        return new_meta
    ids = {g.get('grade_id') for g in new_meta['grades'] if isinstance(g, dict)}
    manual = [g for g in old_meta['grades'] if g['entry_method'] == 'manual' and g['grade_id'] not in ids]
    return dict(new_meta, grades=list(new_meta['grades']) + manual)


def plan(db, lines, batch_id, batch_name='batch', preserve_manual_grades=True):
    """Decide one operation per input line against `db` (read-only here)."""
    registry, src_ids = K.registry_from_db(db), K.source_ids(db)
    operational = set(K.operational_types(db))
    decisions = []
    for n, rec in lines:
        d = Decision(line=n, op='', reason='', record=rec if isinstance(rec, dict) else {'value': rec})
        decisions.append(d)
        if not isinstance(rec, dict) or '__parse_error__' in rec:
            d.op, d.reason = 'REJECT', 'invalid_json'
            continue
        extra = set(rec) - RECORD_FIELDS
        operation = rec.get('operation', 'upsert')
        if extra:
            d.op, d.reason, d.errors = 'REJECT', 'unknown_fields', sorted(extra)
            continue
        if operation not in ('upsert', 'disable'):
            d.op, d.reason = 'REJECT', 'unknown_operation'
            continue
        prov = rec.get('provenance') or {'input_id': f'{batch_id}:{n}', 'input_collection': batch_name}
        if not (isinstance(prov, dict) and isinstance(prov.get('input_id'), str) and prov['input_id']):
            d.op, d.reason = 'REJECT', 'invalid_provenance'
            continue
        d.provenance = {'input_id': prov['input_id'], 'input_collection': prov.get('input_collection')}
        # ---- identity resolution: explicit stable id, else (source_id, source_key); never guessed
        row = None
        if rec.get('document_id') is not None:
            row = db.execute('SELECT * FROM documents WHERE document_id=?', (rec['document_id'],)).fetchone()
            if row is None:
                d.op, d.reason = 'REJECT', 'unknown_document_id'
                continue
            if any(k in rec and rec[k] != row[k] for k in ('source_id', 'source_key')):
                d.op, d.reason, d.document_id = 'QUARANTINE', 'source_key_conflict', row['document_id']
                continue
        else:
            if not (isinstance(rec.get('source_id'), str) and isinstance(rec.get('source_key'), str) and rec['source_key']):
                # identity cannot be proven: held for review, never given a guessed or new identity
                d.op, d.reason = 'QUARANTINE', 'identity_not_provable'
                continue
            rows = db.execute('SELECT * FROM documents WHERE source_id=? AND source_key=?',
                              (rec['source_id'], rec['source_key'])).fetchall()
            if len(rows) > 1:
                d.op, d.reason = 'QUARANTINE', 'ambiguous_source_key'
                d.errors = [r['document_id'] for r in rows]
                continue
            row = rows[0] if rows else None
        if operation == 'disable':
            if row is None:
                d.op, d.reason = 'REJECT', 'unknown_document'
            elif row['enabled']:
                d.op, d.reason, d.document_id, d.old_row = 'DISABLE', 'explicit_disable', row['document_id'], row
            else:
                d.op, d.reason, d.document_id = 'SKIP', 'already_disabled', row['document_id']
            continue
        if row is not None:
            _plan_update(d, rec, row, registry, src_ids, preserve_manual_grades)
        else:
            _plan_insert(d, db, rec, registry, src_ids, operational)
    # ---- the same target twice in one batch is never resolved automatically
    targets = {}
    for d in decisions:
        if d.op not in ('INSERT', 'UPDATE', 'SKIP', 'DISABLE'):
            continue
        keys = [('doc', d.document_id)]
        if d.op == 'INSERT':
            keys.append(('key', d.record['source_id'], d.record['source_key']))
            keys.append(('text', d.document['text_hash']))     # same text under two new keys: not guessed
        for key in keys:
            targets.setdefault(key, []).append(d)
    for group in targets.values():
        if len(group) > 1:
            for d in group:
                d.op, d.reason, d.document = 'QUARANTINE', 'duplicate_in_batch', None
    return decisions


def _validate(d, doc, registry, src_ids):
    errs = [f'{i.code}: {i.message}' for i in validate_document(doc, registry, src_ids) if i.severity == 'error']
    if errs:
        d.op, d.reason, d.errors, d.document = 'REJECT', 'validation_failed', errs, None
    return not errs


def _plan_update(d, rec, row, registry, src_ids, preserve_manual_grades):
    d.document_id, d.old_row = row['document_id'], row
    if 'material_type' in rec and rec['material_type'] != row['material_type']:
        d.op, d.reason = 'REJECT', 'material_type_change'
        return
    old = K.row_to_document(row)
    doc = json.loads(json.dumps(old))
    for k in UPDATABLE:
        if k in rec:
            doc[k] = rec[k]
    if 'metadata' in rec and preserve_manual_grades and isinstance(rec['metadata'], dict):
        doc['metadata'] = _merge_grades(old['metadata'], rec['metadata'])
    if 'enabled' in rec:
        doc['enabled'] = rec['enabled']
    if not isinstance(doc['text'], str) or not isinstance(doc['enabled'], bool):
        d.op, d.reason = 'REJECT', 'invalid_field_type'
        return
    doc['text_hash'] = text_hash(doc['text'])
    try:
        doc['content_hash'] = content_hash(doc)
    except (TypeError, ValueError) as exc:
        d.op, d.reason, d.errors = 'REJECT', 'invalid_field_type', [str(exc)]
        return
    if not _validate(d, doc, registry, src_ids):
        return
    if doc['content_hash'] == old['content_hash'] and doc['enabled'] == old['enabled']:
        d.op, d.reason = 'SKIP', 'unchanged'
        return
    d.op, d.document = 'UPDATE', doc
    d.reindex = doc['title'] != old['title'] or doc['text'] != old['text']
    d.reason = 'content_changed' if d.reindex else ('metadata_changed' if doc['content_hash'] != old['content_hash']
                                                     else 'enabled_changed')


def _plan_insert(d, db, rec, registry, src_ids, operational):
    missing = [k for k in REQUIRED_NEW if k not in rec]
    if missing:
        d.op, d.reason, d.errors = 'REJECT', 'missing_fields', missing
        return
    if rec['material_type'] not in operational:
        d.op, d.reason = 'REJECT', 'type_not_registered_or_not_operational'
        return
    if not isinstance(rec.get('enabled', True), bool):
        d.op, d.reason = 'REJECT', 'invalid_field_type'
        return
    natural = rec.get('natural_document_id')
    if natural is not None:
        if db.execute('SELECT 1 FROM documents WHERE document_id=?', (natural,)).fetchone():
            d.op, d.reason, d.document_id = 'QUARANTINE', 'natural_id_collision', natural
            return
        doc_id, method, status = natural, 'natural_key', 'confirmed'
    else:
        try:
            prefix = registry.get(rec['material_type']).id_prefix or rec['material_type']
        except ValueError:
            prefix = rec['material_type']
        doc_id, method, status = f'{prefix}:uuid:{uuid.uuid4()}', 'uuid_fallback', 'needs_owner_decision'
    if isinstance(rec['text'], str):
        same_text = [r[0] for r in db.execute('SELECT document_id FROM documents WHERE text_hash=? LIMIT 5',
                                              (text_hash(rec['text']),))]
        if same_text:
            # new identity key but the exact text already exists: could be the same item under another
            # key. Not merged, not inserted as a new UUID: held for review.
            d.op, d.reason, d.errors = 'QUARANTINE', 'text_matches_existing_document', same_text
            return
    migration_key = f"src:{rec['source_id']}:{rec['source_key']}"
    if db.execute('SELECT 1 FROM identity_map WHERE migration_key=?', (migration_key,)).fetchone():
        d.op, d.reason = 'QUARANTINE', 'identity_map_conflict'
        return
    entry = {'document_id': doc_id, 'material_type': rec['material_type'], 'source_id': rec['source_id'],
             'source_key': rec['source_key'], 'natural_document_id': natural, 'migration_key': migration_key,
             'legacy_id': None, 'identity_method': method, 'identity_status': status,
             'official_source_identifier': method == 'natural_key', 'notes': None}
    try:
        doc = build_document(_to_source_record(rec, migration_key, d.provenance), entry)
    except (TypeError, ValueError, AttributeError) as exc:
        d.op, d.reason, d.errors = 'REJECT', 'invalid_field_type', [str(exc)]
        return
    if not _validate(d, doc, registry, src_ids):
        return
    d.op, d.reason, d.document_id, d.document, d.identity, d.reindex = 'INSERT', 'new_document', doc_id, doc, entry, True


def apply(db, decisions, release_id, batch_id):
    """Apply INSERT / UPDATE / DISABLE inside the caller's transaction.
    Returns (summary, changed_ids, journal_ops); journal_ops hold exactly what was written."""
    changed, reindexed, ops = [], [], []
    for d in decisions:
        prov = dict(d.provenance or {}, batch_id=batch_id)
        if d.op == 'INSERT':
            K.insert_document(db, d.document, release_id)
            K.add_identity(db, d.identity)
            reindexed.append(d.document_id)
            ops.append({'op': 'insert', 'document': d.document, 'identity': d.identity, 'provenance': prov})
        elif d.op == 'UPDATE':
            if K.update_document(db, d.old_row, d.document, release_id):
                reindexed.append(d.document_id)
            ops.append({'op': 'update', 'document': d.document, 'provenance': prov})
        elif d.op == 'DISABLE':
            K.set_enabled(db, d.document_id, False, release_id)
            ops.append({'op': 'disable', 'document_id': d.document_id, 'provenance': prov})
        else:
            continue
        K.add_provenance(db, d.document_id, d.provenance['input_id'], d.provenance['input_collection'], None, batch_id)
        changed.append(d.document_id)
    return summarize(decisions, batch_id, reindexed), changed, ops


def summarize(decisions, batch_id, reindexed=None):
    counts = {op: sum(d.op == op for d in decisions) for op in OPERATIONS}
    out = {'batch_id': batch_id, 'records': len(decisions), 'operations': counts,
           'reasons': {}, 'changed_documents': sum(counts[o] for o in ('INSERT', 'UPDATE', 'DISABLE'))}
    for d in decisions:
        out['reasons'][f'{d.op}:{d.reason}'] = out['reasons'].get(f'{d.op}:{d.reason}', 0) + 1
    if reindexed is not None:
        out['reindexed_documents'] = len(reindexed)
        out['reindexed_ids'] = reindexed[:200]
    return out


def write_batch_reports(store, batch_id, decisions, summary, fingerprint):
    out = store.batches / batch_id
    out.mkdir(parents=True, exist_ok=True)
    with open(out / 'decisions.jsonl', 'w', encoding='utf-8', newline='\n') as fh:
        for d in decisions:
            fh.write(json.dumps(d.report(), ensure_ascii=False, sort_keys=True) + '\n')
    for op, name in (('QUARANTINE', 'quarantine.jsonl'), ('REJECT', 'rejected.jsonl')):
        rows = [d for d in decisions if d.op == op]
        if rows:
            with open(out / name, 'w', encoding='utf-8', newline='\n') as fh:
                for d in rows:
                    fh.write(json.dumps(dict(d.report(), record=d.record), ensure_ascii=False, sort_keys=True) + '\n')
    (out / 'summary.json').write_text(json.dumps(dict(summary, input=fingerprint), ensure_ascii=False, indent=2,
                                                 sort_keys=True), encoding='utf-8')
    return out


def new_batch_id():
    return 'batch-' + K.utc_now()[:19].replace(':', '').replace('-', '') + '-' + uuid.uuid4().hex[:6]


def run_lines(store, lines, *, batch_name, fingerprint=None, kind='ingest', activate=True, dry_run=False,
              fault=None, preserve_manual_grades=True, build_lines=None, lock_wait=0.0):
    """Plan against the active release; if anything changes, build, validate and (optionally) activate
    a new release. Returns {'summary', 'release', 'reports'}.
    build_lines(db): optional callable producing the input lines from a database state. It is called
    again under the update lock on the working copy, so a change derived from the current state
    (manual grades) can never overwrite a concurrent change."""
    batch_id = new_batch_id()
    with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
        if build_lines:
            lines = build_lines(db)
        preview = plan(db, lines, batch_id, batch_name, preserve_manual_grades)
    summary = summarize(preview, batch_id)
    if dry_run or not summary['changed_documents']:
        reports = write_batch_reports(store, batch_id, preview, dict(summary, dry_run=dry_run, release_id=None), fingerprint)
        return {'summary': summary, 'release': None, 'reports': str(reports)}
    holder = {}

    def _apply(db, release_id):
        current = build_lines(db) if build_lines else lines                          # state under the lock
        decisions = plan(db, current, batch_id, batch_name, preserve_manual_grades)   # authoritative
        holder['decisions'] = decisions
        result, changed, ops = apply(db, decisions, release_id, batch_id)
        holder['summary'] = result
        return result, changed, ops

    try:
        manifest = store.create(_apply, kind=kind, activate=activate, fault=fault, lock_wait=lock_wait)
    finally:
        if 'decisions' in holder:
            write_batch_reports(store, batch_id, holder['decisions'],
                                dict(holder.get('summary') or summarize(holder['decisions'], batch_id),
                                     release_id=None), fingerprint)
    reports = write_batch_reports(store, batch_id, holder['decisions'],
                                  dict(holder['summary'], release_id=manifest['release_id']), fingerprint)
    return {'summary': holder['summary'], 'release': {k: manifest[k] for k in ('release_id', 'parent_release_id')},
            'activated': activate, 'reports': str(reports)}


def run_batch_file(store, path, **kw):
    adapter = JsonlBatchAdapter(path)
    lines = list(adapter.iter_records())
    return run_lines(store, lines, batch_name=adapter.path.name, fingerprint=adapter.input_fingerprint(), **kw)


# ---------------------------------------------------------------- registry changes (also releases)
def register_type(store, spec_json, activate=True):
    from .typespecs import describe, typespec_from_json
    ts = typespec_from_json(spec_json)
    with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
        row = db.execute('SELECT origin FROM types WHERE type_id=?', (ts.type_id,)).fetchone()
    if row and row['origin'] == 'builtin':
        raise ContractError(f'{ts.type_id} is a builtin type')

    def _apply(db, release_id):
        K.put_type(db, ts.type_id, ts.version, ts.operational, 'declared', describe(ts))
        # re-validate every existing document of this type against the new spec
        existing = [r[0] for r in db.execute('SELECT document_id FROM documents WHERE material_type=?', (ts.type_id,))]
        return ({'type_registered': ts.type_id, 'operational': ts.operational, 'documents_revalidated': len(existing)},
                existing, [{'op': 'put_type', 'type_id': ts.type_id, 'version': ts.version, 'operational': ts.operational,
                            'origin': 'declared', 'spec': describe(ts)}])
    return store.create(_apply, kind='register_type', activate=activate)


def register_source(store, entry, activate=True):
    if not (isinstance(entry, dict) and isinstance(entry.get('source_id'), str) and entry['source_id'].startswith('src.')
            and isinstance(entry.get('name'), str) and entry['name']):
        raise ContractError('source entry needs source_id (src.*) and name')

    def _apply(db, release_id):
        K.put_source(db, entry)
        return {'source_registered': entry['source_id']}, [], [{'op': 'put_source', 'entry': entry}]
    return store.create(_apply, kind='register_source', activate=activate)
