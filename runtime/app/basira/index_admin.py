"""`launch.py index ...`: keep the semantic index in step with the active knowledge release.

All index work is done by the frozen E_SEMANTIC_V1 code (basira_sem): validate_index, update_index (incremental:
re-encodes only documents whose embedding input changed, drops disabled ones, writes a NEW index directory and never
modifies the old one) and Builder (full, resumable build). This module only chooses the inputs: the active release,
the approved model and chunking, and an output root under the data directory.
"""
import json
from pathlib import Path

from .engines import APPROVED_MODEL_KEY, EngineUnavailable, approved_index_manifests, select_index, _frozen_paths


def _active(engine):
    release_id = engine.store.active_id()
    engine.engines.pin(release_id, engine.store.db_path(release_id))
    return release_id, Path(engine.store.db_path(release_id))


def _summary(d, man, fp):
    return {'index_id': man['index_id'], 'path': str(d), 'knowledge_release': man.get('knowledge_release'),
            'knowledge_fingerprint': man['knowledge_fingerprint']['sha256'], 'n_documents': man.get('n_documents'),
            'n_chunks': man.get('n_chunks'), 'compatible_with_active_release': man['knowledge_fingerprint']['sha256'] == fp,
            'parent_index': (man.get('parent_index') or {}).get('index_id')}


def run_index_command(engine, a):
    _frozen_paths()
    es = engine.engines
    with es.lock:
        release_id, db = _active(engine)
        fp = es.fingerprint()
        out_root = Path(getattr(a, 'out', None) or es.data_dir / 'semantic_indexes')
        if a.action == 'status':
            found = [_summary(d, m, fp) for d, m in approved_index_manifests(es.roots)]
            try:
                selected = select_index(es.roots, fp, verify_files=False)[1]['index_id']
                state = 'ready'
            except EngineUnavailable as e:
                selected, state = None, e.reason
            return {'release_id': release_id, 'knowledge_fingerprint': fp, 'state': state, 'selected_index': selected,
                    'roots': [str(r) for r in es.roots], 'indexes': found}
        if a.action == 'validate':
            from basira_sem import kb
            from basira_sem.index import validate_index
            d = Path(a.index) if a.index else select_index(es.roots, fp, verify_files=False)[0]
            con = kb.open_ro(str(db))
            try:
                rep = validate_index(d, con)
            finally:
                con.close()
            return dict(rep, index=str(d), release_id=release_id)
        if a.action == 'update':
            from basira_sem.incremental import update_index
            try:
                d, man = select_index(es.roots, fp, verify_files=False)
                return {'status': 'no_change', 'detail': 'an index for the active content already exists',
                        'index_id': man['index_id'], 'path': str(d)}
            except EngineUnavailable as e:
                if e.reason != 'semantic_index_incompatible':
                    raise
            if a.source:
                src = Path(a.source)
            else:
                src = _best_source(engine, release_id)
            enc = es._load_encoder('semantic')
            out_root.mkdir(parents=True, exist_ok=True)
            r = update_index(src, str(db), out_root, enc)
            return dict(r['report'], index_dir=r.get('index_dir'), source_index=str(src), release_id=release_id)
        if a.action == 'build':
            from basira_sem import registry
            from basira_sem.builder import Builder
            enc = es._load_encoder('semantic')
            out_root.mkdir(parents=True, exist_ok=True)
            b = Builder(str(db), enc, registry.model(APPROVED_MODEL_KEY), registry.chunking('C1'), out_root,
                        batch_size=a.batch_size, log=lambda m: print(m, flush=True))
            r = b.run()
            return {'status': r['status'], 'index_id': r['index_id'], 'path': str(out_root / r['index_id']),
                    'release_id': release_id}
    raise SystemExit(f'unknown index action {a.action}')


def _best_source(engine, release_id):
    """The index built for the parent release's content if there is one (fewest documents to re-encode), else the
    last approved-configuration index by id. Any approved index gives the same result; only the work differs."""
    from basira_sem import kb
    es = engine.engines
    cands = approved_index_manifests(es.roots)
    if not cands:
        raise EngineUnavailable('semantic', 'semantic_index_unavailable', 'no index to update from; run index build')
    parent = engine.store.manifest(release_id).get('parent_release_id')
    pdb = Path(engine.store.db_path(parent)) if parent else None
    if pdb is not None and pdb.is_file():
        con = kb.open_ro(str(pdb))
        try:
            pfp = kb.knowledge_fingerprint(con)['sha256']
        finally:
            con.close()
        for d, m in cands:
            if m['knowledge_fingerprint']['sha256'] == pfp:
                return d
    return sorted(cands, key=lambda x: x[1]['index_id'])[-1][0]


def manifest_of(path):
    return json.loads((Path(path) / 'index_manifest.json').read_text(encoding='utf-8'))
