"""Stable document identity: natural key first, persistent UUID mapping as fallback.

Resolution order for each record:
1. A saved mapping for its migration_key  -> reuse it (stability across re-exports).
2. Its natural_document_id, if unique in the batch and not used by another mapping -> natural key.
3. Otherwise a UUID is generated once and stored; the case is flagged for an owner decision.
The text hash is never used as identity, and matching texts are never merged.
"""
import collections
import json
import uuid

from .hashing import jsonl_line
from .issues import Issue

METHODS = ('natural_key', 'uuid_fallback')
STATUSES = ('confirmed', 'needs_owner_decision')


class IdentityMap:
    def __init__(self, entries=None):
        self.by_migration = {}
        for e in entries or ():
            if e['migration_key'] in self.by_migration:
                raise ValueError(f'Duplicate migration_key in identity map: {e["migration_key"]}')
            self.by_migration[e['migration_key']] = e

    @classmethod
    def load(cls, path):
        with open(path, encoding='utf-8') as fh:
            return cls(json.loads(line) for line in fh if line.strip())

    def get(self, migration_key):
        return self.by_migration.get(migration_key)


def resolve(records, identity_map=None, uuid_factory=uuid.uuid4):
    """Returns (entries, issues); entries[i] belongs to records[i]."""
    identity_map = identity_map or IdentityMap()
    issues = []
    natural_counts = collections.Counter(r.natural_document_id for r in records if r.natural_document_id)
    mapped_ids = {e['document_id'] for e in identity_map.by_migration.values()}
    entries = []
    for r in records:
        saved = identity_map.get(r.migration_key)
        note = r.identity_note
        if saved:
            if saved['material_type'] != r.material_type:
                issues.append(Issue('error', 'identity_type_changed', 'mapped record changed material_type', saved['document_id']))
            doc_id, method, status = saved['document_id'], saved['identity_method'], saved['identity_status']
            note = saved.get('notes') or note
            reused = True
        elif r.natural_document_id and natural_counts[r.natural_document_id] == 1 and r.natural_document_id not in mapped_ids:
            doc_id, method, status, reused = r.natural_document_id, 'natural_key', 'confirmed', False
        else:
            prefix = r.natural_document_id.split(':', 1)[0] if r.natural_document_id else r.material_type
            doc_id = f'{prefix}:uuid:{uuid_factory()}'
            method, status, reused = 'uuid_fallback', 'needs_owner_decision', False
            if r.natural_document_id and natural_counts[r.natural_document_id] > 1:
                note = (note + '; ' if note else '') + \
                    f'natural key {r.natural_document_id} shared by {natural_counts[r.natural_document_id]} records'
            elif not r.natural_document_id:
                note = (note + '; ' if note else '') + 'no stable source key available'
        entries.append({'document_id': doc_id, 'material_type': r.material_type, 'source_id': r.source_id,
                        'source_key': r.source_key, 'natural_document_id': r.natural_document_id,
                        'migration_key': r.migration_key, 'legacy_id': (r.legacy or {}).get('legacy_id'),
                        'identity_method': method, 'identity_status': status,
                        'official_source_identifier': method == 'natural_key',
                        'reused_from_map': reused, 'notes': note})
    counts = collections.Counter(e['document_id'] for e in entries)
    for doc_id, n in counts.items():
        if n > 1:
            issues.append(Issue('error', 'identity_collision', f'{n} records resolved to the same document_id', doc_id))
    return entries, issues


def map_line(entry):
    """Persisted form: run-specific flag reused_from_map is not stored."""
    return jsonl_line({k: v for k, v in entry.items() if k != 'reused_from_map'})
