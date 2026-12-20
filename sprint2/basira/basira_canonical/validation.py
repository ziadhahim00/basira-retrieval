"""Shared validation for canonical documents and provenance (type-agnostic core + registry checks)."""
import collections
import json
import re

from .hashing import (CONTENT_HASH_SPEC, LEGACY_CONTENT_HASH_SPEC, TEXT_HASH_SPEC, canonical_json, content_hash,
                      legacy_content_hash, text_hash)
from .issues import Issue

SCHEMA_VERSION = 'basira-canonical-1'
CORE_FIELDS = ('document_id', 'material_type', 'title', 'text', 'source_id', 'source_key', 'reference',
               'original_url', 'language', 'text_hash', 'content_hash', 'metadata', 'enabled')
TECHNICAL_FIELDS = ('schema_version', 'hash_specs', 'identity', 'legacy')
LEGACY_COLUMNS = ('material_type', 'title', 'source_id', 'source_name', 'origin_url', 'collection', 'reference',
                  'text_hash', 'review_status', 'enabled', 'revision')
_HEX64 = re.compile(r'[0-9a-f]{64}')

_CORE_TYPES = {'document_id': (str,), 'material_type': (str,), 'title': (str,), 'text': (str,), 'source_id': (str,),
               'source_key': (str, type(None)), 'reference': (str,), 'original_url': (str, type(None)),
               'language': (str,), 'text_hash': (str,), 'content_hash': (str,), 'metadata': (dict,), 'enabled': (bool,)}


def validate_document(doc, registry, source_ids):
    issues = []
    did = doc.get('document_id') if isinstance(doc, dict) else None
    if not isinstance(doc, dict):
        return [Issue('error', 'document_not_object', 'record is not an object')]
    expected = set(CORE_FIELDS) | set(TECHNICAL_FIELDS)
    if set(doc) != expected:
        issues.append(Issue('error', 'document_fields', f'missing={sorted(expected - set(doc))} extra={sorted(set(doc) - expected)}', did))
        return issues
    for k, types in _CORE_TYPES.items():
        if not isinstance(doc[k], types):
            issues.append(Issue('error', 'core_wrong_type', f'{k}: {type(doc[k]).__name__}', did))
    if issues:
        return issues
    for k in ('document_id', 'title', 'text', 'reference', 'language'):
        if not doc[k].strip():
            issues.append(Issue('error', 'core_empty', f'{k} is empty', did))
    if doc['schema_version'] != SCHEMA_VERSION:
        issues.append(Issue('error', 'schema_version', str(doc['schema_version']), did))
    if doc['hash_specs'] != {'text_hash': TEXT_HASH_SPEC, 'content_hash': CONTENT_HASH_SPEC}:
        issues.append(Issue('error', 'hash_specs', str(doc['hash_specs']), did))
    if doc['source_id'] not in source_ids:
        issues.append(Issue('error', 'unregistered_source', doc['source_id'], did))
    if doc['material_type'] == doc['source_id']:
        issues.append(Issue('error', 'type_equals_source', 'material_type and source_id must differ', did))
    if doc['original_url'] is not None and not doc['original_url'].startswith('https://'):
        issues.append(Issue('warning', 'url_not_https', doc['original_url'], did))
    if not _HEX64.fullmatch(doc['text_hash']) or doc['text_hash'] != text_hash(doc['text']):
        issues.append(Issue('error', 'text_hash_mismatch', 'text_hash does not match text', did))
    if doc['content_hash'] != content_hash(doc):
        issues.append(Issue('error', 'content_hash_mismatch', 'content_hash does not match content', did))
    ident = doc['identity']
    if not isinstance(ident, dict) or set(ident) != {'method', 'status'}:
        issues.append(Issue('error', 'identity_block', 'identity must be {method,status}', did))
    issues.extend(registry.validate_metadata(doc))
    if doc['legacy'] is not None:
        issues.extend(validate_legacy(doc))
    return issues


def validate_legacy(doc):
    did, lg = doc['document_id'], doc['legacy']
    need = {'legacy_id', 'legacy_rowid', 'legacy_content_hash', 'legacy_hash_spec', 'columns', 'metadata', 'metadata_raw'}
    if not isinstance(lg, dict) or set(lg) != need:
        return [Issue('error', 'legacy_block', 'legacy block fields mismatch', did)]
    if lg['legacy_hash_spec'] != LEGACY_CONTENT_HASH_SPEC or set(lg['columns']) != set(LEGACY_COLUMNS):
        return [Issue('error', 'legacy_block', 'legacy spec/columns mismatch', did)]
    issues = []
    cols = lg['columns']
    if cols['text_hash'] != doc['text_hash']:
        issues.append(Issue('error', 'legacy_text_hash_mismatch', 'legacy text_hash differs from text_hash', did))
    fields = dict(cols, id=lg['legacy_id'], text=doc['text'], metadata=lg['metadata'])
    if legacy_content_hash(fields) != lg['legacy_content_hash']:
        issues.append(Issue('error', 'legacy_content_hash_mismatch', 'legacy content hash not reproducible', did))
    if lg['metadata_raw'] is not None and json.loads(lg['metadata_raw']) != lg['metadata']:
        issues.append(Issue('error', 'legacy_metadata_raw_mismatch', 'raw metadata differs from parsed metadata', did))
    return issues


def validate_export(documents, provenance, registry, source_ids, expected=None):
    """Whole-export checks. Returns (issues, checks) where checks is a dict of named results."""
    issues, checks = [], collections.OrderedDict()
    per_doc_errors = 0
    for d in documents:
        found = validate_document(d, registry, source_ids)
        per_doc_errors += sum(1 for i in found if i.severity == 'error')
        issues.extend(found)
    ids = [d['document_id'] for d in documents]
    legacy_ids = [d['legacy']['legacy_id'] for d in documents if d.get('legacy')]
    dup_ids = [k for k, v in collections.Counter(ids).items() if v > 1]
    dup_legacy = [k for k, v in collections.Counter(legacy_ids).items() if v > 1]
    for k in dup_ids:
        issues.append(Issue('error', 'duplicate_document_id', 'document_id not unique', k))
    for k in dup_legacy:
        issues.append(Issue('error', 'duplicate_legacy_id', f'legacy id {k} appears twice'))
    idset = set(ids)
    orphan = [p for p in provenance if p['document_id'] not in idset]
    covered = {p['document_id'] for p in provenance}
    without = idset - covered
    prov_keys = collections.Counter((p['document_id'], p['input_id']) for p in provenance)
    dup_prov = [k for k, v in prov_keys.items() if v > 1]
    for p in orphan[:50]:
        issues.append(Issue('error', 'orphan_provenance', f'input {p["input_id"]}', p['document_id']))
    for d in sorted(without)[:50]:
        issues.append(Issue('error', 'document_without_provenance', 'no provenance record', d))
    for k in dup_prov[:50]:
        issues.append(Issue('error', 'duplicate_provenance', f'input {k[1]}', k[0]))
    by_type = collections.Counter(d['material_type'] for d in documents)
    checks['completeness'] = {'documents': len(documents), 'by_type': dict(sorted(by_type.items())),
                              'provenance': len(provenance)}
    if expected:
        mism = {k: {'expected': v, 'actual': (len(documents) if k == 'documents' else len(provenance) if k == 'provenance'
                                              else by_type.get(k, 0))}
                for k, v in expected.items()}
        bad = {k: v for k, v in mism.items() if v['expected'] != v['actual']}
        checks['completeness']['expected_comparison'] = mism
        for k, v in bad.items():
            issues.append(Issue('error', 'count_mismatch', f'{k}: expected {v["expected"]} got {v["actual"]}'))
    checks['uniqueness'] = {'duplicate_document_ids': len(dup_ids), 'duplicate_legacy_ids': len(dup_legacy),
                            'duplicate_provenance_pairs': len(dup_prov)}
    checks['referential_integrity'] = {'orphan_provenance': len(orphan), 'documents_without_provenance': len(without)}
    checks['per_document_errors'] = per_doc_errors
    return issues, checks


def summarize(issues):
    by = collections.Counter((i.severity, i.code) for i in issues)
    return {'errors': sum(v for (s, _), v in by.items() if s == 'error'),
            'warnings': sum(v for (s, _), v in by.items() if s == 'warning'),
            'infos': sum(v for (s, _), v in by.items() if s == 'info'),
            'by_code': {f'{s}:{c}': v for (s, c), v in sorted(by.items())}}
