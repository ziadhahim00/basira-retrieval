"""Restore a knowledge base from permanent data: the approved canonical export + the change journal.

Every release writes `journal/<release_id>.json` (releases.py) holding exactly what it changed:
documents as written (incl. manual grades), new identity-map entries, provenance, type and source
registrations. Following the parent chain of a release back to its initial build and replaying the
operations reproduces that release's content (documents, hashes, identities, provenance, grades,
types, sources) in a new data directory — release files themselves need not be kept.
"""
import json
from pathlib import Path

from basira_canonical.hashing import sha256_file

from . import knowledge as K
from .errors import ReleaseError
from .releases import ReleaseStore


def load_chain(journal_dir, target):
    journal_dir = Path(journal_dir)
    chain, rid = [], target
    while rid:
        path = journal_dir / f'{rid}.json'
        if not path.is_file():
            raise ReleaseError(f'journal entry missing for release {rid} (chain to {target} is incomplete)')
        entry = json.loads(path.read_text(encoding='utf-8'))
        chain.append(entry)
        rid = entry['parent_release_id']
    chain.reverse()
    if chain[0]['kind'] != 'initial_build':
        raise ReleaseError('journal chain does not start with an initial build')
    return chain


def _replay(db, release_id, entries):
    changed, ops = [], []
    for entry in entries:
        for op in entry['operations']:
            kind = op['op']
            if kind == 'insert':
                K.insert_document(db, op['document'], release_id)
                K.add_identity(db, op['identity'])
            elif kind == 'update':
                old = db.execute('SELECT * FROM documents WHERE document_id=?', (op['document']['document_id'],)).fetchone()
                if old is None:
                    raise ReleaseError(f"replay: update of unknown document {op['document']['document_id']}")
                K.update_document(db, old, op['document'], release_id)
            elif kind == 'disable':
                K.set_enabled(db, op['document_id'], False, release_id)
            elif kind == 'put_type':
                K.put_type(db, op['type_id'], op['version'], op['operational'], op['origin'], op['spec'])
            elif kind == 'put_source':
                K.put_source(db, op['entry'])
            else:
                raise ReleaseError(f'replay: unknown journal operation {kind!r}')
            if kind in ('insert', 'update', 'disable'):
                did = op['document']['document_id'] if 'document' in op else op['document_id']
                p = op['provenance']
                K.add_provenance(db, did, p['input_id'], p.get('input_collection'), None, p.get('batch_id'))
                changed.append(did)
            ops.append(op)
    summary = {'restored_from': [e['release_id'] for e in entries], 'operations': len(ops)}
    return summary, changed, ops


def restore(canonical_dir, journal_dir, data_dir, target):
    """Rebuild release `target` into the empty data directory `data_dir`. Returns a verification report."""
    store = ReleaseStore(data_dir)
    if store.active_file.exists():
        raise ReleaseError(f'{data_dir} already has an active release; restore needs an empty data directory')
    chain = load_chain(journal_dir, target)
    origin = chain[0]['operations'][0]['origin']
    if sha256_file(Path(canonical_dir) / 'documents.jsonl') != origin['documents_sha256']:
        raise ReleaseError('canonical documents.jsonl differs from the one the journal chain was built from')
    store.create(None, kind='initial_build',
                 from_scratch=lambda path, rid: K.build_from_canonical(canonical_dir, path, rid))
    if len(chain) > 1:
        store.create(lambda db, rid: _replay(db, rid, chain[1:]), kind='restore')
    # verify: final state of every journaled document and the recorded counts
    final = {}
    for entry in chain[1:]:
        for op in entry['operations']:
            if 'document' in op:
                final[op['document']['document_id']] = op['document']
    from contextlib import closing
    with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
        mismatched = [did for did, doc in final.items() if K.row_to_document(
            db.execute('SELECT * FROM documents WHERE document_id=?', (did,)).fetchone()) | {'enabled': doc['enabled']}
            != doc]
        counts = K.counts(db)
    expected = chain[-1]['result']
    got = {k: counts[k] for k in ('documents', 'provenance', 'identity_map')}
    report = {'target_release': target, 'restored_release': store.active_id(), 'chain_length': len(chain),
              'journaled_documents': len(final), 'document_mismatches': mismatched, 'expected_counts': expected,
              'restored_counts': got}
    report['verified'] = not mismatched and expected == got
    if not report['verified']:
        raise ReleaseError(f'restore verification failed: {report}')
    return report
