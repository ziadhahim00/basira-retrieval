"""Shared export pipeline: adapter records -> identity -> canonical documents -> validation -> JSONL files.

Nothing in here knows about a particular source or knowledge type."""
import collections
import datetime
import json
import os
import platform
import sqlite3
import sys

from .hashing import (CONTENT_HASH_FIELDS, CONTENT_HASH_SPEC, LEGACY_CONTENT_FIELDS, LEGACY_CONTENT_HASH_SPEC,
                      TEXT_HASH_SPEC, content_hash, jsonl_line, sha256_file, text_hash)
from .identity import IdentityMap, map_line, resolve
from .validation import SCHEMA_VERSION, summarize, validate_export

EXPORT_SCHEMA_VERSION = 'basira-export-1'
DETERMINISTIC_FILES = ('documents.jsonl', 'provenance.jsonl', 'identity_map.jsonl', 'sources.json',
                       'snapshot_context.json', 'validation_report.json')
RUN_SPECIFIC_FILES = ('export_manifest.json',)
INFO_EXAMPLES = 20


def pretty(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n'


def build_document(record, entry):
    doc = {'schema_version': SCHEMA_VERSION, 'document_id': entry['document_id'],
           'material_type': record.material_type, 'title': record.title, 'text': record.text,
           'source_id': record.source_id, 'source_key': record.source_key, 'reference': record.reference,
           'original_url': record.original_url, 'language': record.language, 'text_hash': text_hash(record.text),
           'content_hash': None, 'metadata': record.metadata, 'enabled': record.enabled,
           'hash_specs': {'text_hash': TEXT_HASH_SPEC, 'content_hash': CONTENT_HASH_SPEC},
           'identity': {'method': entry['identity_method'], 'status': entry['identity_status']},
           'legacy': record.legacy}
    doc['content_hash'] = content_hash(doc)
    return doc


def missing_value_stats(documents):
    """Null/empty counts of type metadata fields: unknown values, not errors."""
    out = collections.defaultdict(lambda: collections.defaultdict(int))
    totals = collections.Counter()
    for d in documents:
        totals[d['material_type']] += 1
        for k, v in d['metadata'].items():
            if k == 'additional':
                continue
            if v is None or v == [] or v == '':
                out[d['material_type']][k] += 1
    return {t: {'documents': totals[t], 'null_or_empty': dict(sorted(out[t].items()))} for t in sorted(totals)}


def environment_info():
    return {'python': sys.version.split()[0], 'implementation': platform.python_implementation(),
            'sqlite': sqlite3.sqlite_version, 'platform': platform.platform(), 'machine': platform.machine(),
            'cpu_count': os.cpu_count()}


def identity_counts(counter):
    """Aggregate a Counter keyed by (material_type, method, status).

    Totals are summed over material types. (Before the S1.2 closeout fix this was a dict
    comprehension keyed by 'method/status' only, so each material type overwrote the previous
    one instead of adding to it.)
    """
    by_method_status = collections.Counter()
    by_type = collections.defaultdict(collections.Counter)
    for (t, m, s), n in counter.items():
        by_method_status[f'{m}/{s}'] += n
        by_type[t][f'{m}/{s}'] += n
    return {'by_method_status': dict(sorted(by_method_status.items())),
            'by_type': {t: dict(sorted(c.items())) for t, c in sorted(by_type.items())},
            'total': sum(counter.values())}


def run_export(adapter, registry, out_dir, identity_map=None, expected=None, limitations=(), uuid_factory=None):
    os.makedirs(out_dir, exist_ok=True)
    started = datetime.datetime.now(datetime.timezone.utc)
    records = list(adapter.iter_records())
    records.sort(key=lambda r: r.order_key if r.order_key is not None else (r.migration_key,))
    kwargs = {'uuid_factory': uuid_factory} if uuid_factory else {}
    entries, id_issues = resolve(records, identity_map or IdentityMap(), **kwargs)
    for r, e in zip(records, entries):
        adapter.finalize(r, e['document_id'])
    documents = [build_document(r, e) for r, e in zip(records, entries)]
    provenance = []
    for r, e in zip(records, entries):
        for p in sorted(r.provenance, key=lambda x: x['input_id']):
            provenance.append({'document_id': e['document_id'], 'legacy_id': (r.legacy or {}).get('legacy_id'),
                               'input_id': p['input_id'], 'input_collection': p.get('input_collection')})
    sources = adapter.sources()
    issues = list(getattr(adapter, 'issues', [])) + id_issues
    v_issues, checks = validate_export(documents, provenance, registry, {s['source_id'] for s in sources}, expected)
    issues += v_issues
    summary = summarize(issues)
    status = 'passed' if summary['errors'] == 0 else 'failed'
    ident = collections.Counter((e['material_type'], e['identity_method'], e['identity_status']) for e in entries)
    pending = [{'document_id': e['document_id'], 'legacy_id': e['legacy_id'], 'source_key': e['source_key'],
                'notes': e['notes']} for e in entries if e['identity_status'] != 'confirmed']
    by_sev = collections.defaultdict(list)
    for i in issues:
        by_sev[i.severity].append(i.as_dict())
    infos = collections.defaultdict(list)
    for i in by_sev['info']:
        infos[i['code']].append(i)
    report = {'status': status, 'schema_version': SCHEMA_VERSION, 'summary': summary, 'checks': checks,
              'identity': {'by_type_method_status': [{'material_type': t, 'method': m, 'status': s, 'count': n}
                                                     for (t, m, s), n in sorted(ident.items())],
                           'needs_owner_decision': pending},
              'missing_values': missing_value_stats(documents),
              'errors': by_sev['error'], 'warnings': by_sev['warning'],
              'info': {code: {'count': len(v), 'examples': v[:INFO_EXAMPLES]} for code, v in sorted(infos.items())},
              'registry': registry.describe()}
    with open(os.path.join(out_dir, 'documents.jsonl'), 'w', encoding='utf-8', newline='\n') as fh:
        for d in documents:
            fh.write(jsonl_line(d))
    with open(os.path.join(out_dir, 'provenance.jsonl'), 'w', encoding='utf-8', newline='\n') as fh:
        for p in provenance:
            fh.write(jsonl_line(p))
    with open(os.path.join(out_dir, 'identity_map.jsonl'), 'w', encoding='utf-8', newline='\n') as fh:
        for e in entries:
            fh.write(map_line(e))
    for name, value in (('sources.json', {'sources': sources}), ('snapshot_context.json', adapter.context()),
                        ('validation_report.json', report)):
        with open(os.path.join(out_dir, name), 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(pretty(value))
    files = {name: {'bytes': os.path.getsize(os.path.join(out_dir, name)),
                    'sha256': sha256_file(os.path.join(out_dir, name))} for name in DETERMINISTIC_FILES}
    manifest = {'export_schema_version': EXPORT_SCHEMA_VERSION, 'document_schema_version': SCHEMA_VERSION,
                'status': status, 'adapter': adapter.name, 'input': adapter.input_fingerprint(),
                'started_at': started.isoformat(timespec='seconds'),
                'finished_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
                'identity_map_input': 'provided' if identity_map and identity_map.by_migration else 'none (new mapping created)',
                'hash_specifications': {
                    'text_hash': {'id': TEXT_HASH_SPEC, 'definition': 'SHA-256 of UTF-8 bytes of text; no Unicode normalization'},
                    'content_hash': {'id': CONTENT_HASH_SPEC, 'fields': list(CONTENT_HASH_FIELDS),
                                     'definition': 'SHA-256 of canonical JSON (sort_keys, separators=(",",":"), ensure_ascii=False, allow_nan=False) of the listed fields plus hash_spec; excludes enabled, identity, legacy, schema labels and run data'},
                    'legacy_content_hash': {'id': LEGACY_CONTENT_HASH_SPEC, 'fields': list(LEGACY_CONTENT_FIELDS),
                                            'definition': 'unchanged prototype-1 algorithm (basira_kb.core.canonical + digest)'}},
                'record_counts': {'documents': len(documents), 'provenance': len(provenance), 'identity_map': len(entries),
                                  'by_type': checks['completeness']['by_type'],
                                  'identity': identity_counts(ident)},
                'validation': {'errors': summary['errors'], 'warnings': summary['warnings'], 'infos': summary['infos']},
                'files': files, 'deterministic_files': list(DETERMINISTIC_FILES), 'run_specific_files': list(RUN_SPECIFIC_FILES),
                'environment': environment_info(), 'known_limitations': list(limitations)}
    with open(os.path.join(out_dir, 'export_manifest.json'), 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(pretty(manifest))
    return {'status': status, 'summary': summary, 'documents': len(documents), 'provenance': len(provenance),
            'entries': entries, 'out_dir': out_dir}
