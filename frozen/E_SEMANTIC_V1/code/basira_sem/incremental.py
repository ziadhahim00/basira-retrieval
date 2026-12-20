"""Incremental index update for a new knowledge release, without re-encoding unchanged inputs.

| Data operation          | Action here                                                                      |
|-------------------------|----------------------------------------------------------------------------------|
| insert                  | chunk + encode the new document                                                  |
| text update             | re-chunk; encode chunks whose embedding_input_hash is new, reuse identical ones  |
| title update            | same (the title is part of the embedding input)                                  |
| metadata-only update    | text + title unchanged -> chunk records and vectors reused as-is                 |
| hadith grade update     | metadata only (grades are not in the embedding input) -> reused                  |
| disable                 | document dropped from the new index (and masked at query time)                  |
| model revision change   | refused: build a separate index                                                  |
| chunking config change  | refused: build a separate index                                                  |

The decision key is `embedding_input_hash` (sha256 of the exact model input), not content_hash, which also changes on
metadata-only edits. The old index is never modified; the new one is written to its own directory and becomes
'complete' only after validate_index() passes against the new release.
"""
import json
import os
import time
from pathlib import Path

import numpy as np

from . import kb
from .builder import (PUBLIC_CHUNK_FIELDS, BuildRefused, atomic_write_text, default_index_id, environment,
                      sha256_file)
from .chunking import Chunker, prepare_chunks
from .index import validate_index


def update_index(old_dir, new_db, out_root, encoder, index_id=None, batch_size=16, chunk_cfg=None):
    t0 = time.perf_counter()
    old_dir = Path(old_dir)
    old_man = json.loads((old_dir / 'index_manifest.json').read_text(encoding='utf-8'))
    if old_man.get('status') != 'complete':
        raise BuildRefused('the previous index is not complete')
    mcfg = dict(old_man['model'])
    if encoder.cfg.get('model_id') not in (mcfg['model_id'], 'mock') or \
            encoder.cfg.get('revision') not in (mcfg['revision'], 'mock'):
        raise BuildRefused('model or model revision changed: build a separate index instead of updating')
    ccfg = chunk_cfg or old_man['chunking']
    if ccfg != old_man['chunking']:
        raise BuildRefused('chunking configuration changed: build a separate index instead of updating')
    old_chunks = [json.loads(l) for l in open(old_dir / 'chunks.jsonl', encoding='utf-8')]
    old_vecs = np.load(old_dir / 'vectors.npy', mmap_mode='r')
    by_doc, by_input = {}, {}
    for i, c in enumerate(old_chunks):
        by_doc.setdefault(c['document_id'], []).append(i)
        by_input.setdefault(c['embedding_input_hash'], i)

    con = kb.open_ro(new_db)
    fp = kb.knowledge_fingerprint(con)
    if fp['sha256'] == old_man['knowledge_fingerprint']['sha256']:
        return {'report': {'status': 'no_change', 'index_id': old_man['index_id']}}
    all_docs = list(kb.iter_documents(con, include_disabled=True))
    enabled = [d for d in all_docs if d['enabled']]
    rep = {'documents_new_release': len(all_docs), 'documents_enabled': len(enabled),
           'documents_disabled_dropped': sum(1 for d in all_docs if not d['enabled'] and d['document_id'] in by_doc),
           'documents_removed': len(set(by_doc) - {d['document_id'] for d in all_docs}),
           'documents_reused_unchanged': 0, 'documents_inserted': 0, 'documents_rechunked_changed': 0,
           'vectors_reused': 0, 'vectors_encoded': 0}
    recs, src = [], []          # src[i] = old row index or None (to encode)
    to_chunk = []
    plan = []                   # per enabled doc: ('reuse', [old idx]) or ('chunk', doc)
    for d in enabled:
        idx = by_doc.get(d['document_id'])
        if idx and old_chunks[idx[0]]['document_text_hash'] == d['text_hash'] and \
                old_chunks[idx[0]]['title_hash'] == kb.sha256_text(d['title'] or ''):
            plan.append(('reuse', idx))
            rep['documents_reused_unchanged'] += 1
        else:
            plan.append(('chunk', d))
            to_chunk.append(d)
            rep['documents_inserted' if idx is None else 'documents_rechunked_changed'] += 1
    chunker = Chunker(encoder.tokenizer, dict(mcfg, max_seq_length=mcfg['max_seq_length']), ccfg)
    new_recs = prepare_chunks(chunker, to_chunk) if to_chunk else []
    new_by_doc = {}
    for r in new_recs:
        new_by_doc.setdefault(r['document_id'], []).append(r)
    inputs = []
    for kind, x in plan:
        if kind == 'reuse':
            for i in x:
                recs.append(old_chunks[i])
                src.append(i)
            rep['vectors_reused'] += len(x)
        else:
            for r in new_by_doc[x['document_id']]:
                j = by_input.get(r['embedding_input_hash'])
                recs.append({k: r[k] for k in PUBLIC_CHUNK_FIELDS})
                if j is not None:
                    src.append(j)
                    rep['vectors_reused'] += 1
                else:
                    src.append(None)
                    inputs.append(r['_input'])
    t_enc = time.perf_counter()
    enc_v = encoder.encode(inputs, batch_size=batch_size) if inputs else np.zeros((0, old_vecs.shape[1]), np.float32)
    enc_s = time.perf_counter() - t_enc
    rep['vectors_encoded'] = len(inputs)
    vecs = np.zeros((len(recs), old_vecs.shape[1]), dtype=np.float32)
    k = 0
    for i, s in enumerate(src):
        if s is None:
            vecs[i] = enc_v[k]
            k += 1
        else:
            vecs[i] = old_vecs[s]

    mcfg_key = dict(mcfg)
    index_id = index_id or default_index_id(mcfg_key, ccfg, fp['sha256'])
    out = Path(out_root) / index_id
    if (out / 'index_manifest.json').exists():
        raise BuildRefused(f'{out} already exists; old and new indexes are kept side by side')
    out.mkdir(parents=True)
    atomic_write_text(out / 'index_manifest.json', json.dumps({'index_id': index_id, 'status': 'building'}))
    with open(out / 'vectors.npy.tmp', 'wb') as f:
        np.save(f, vecs)
    os.replace(out / 'vectors.npy.tmp', out / 'vectors.npy')
    with open(out / 'chunks.jsonl', 'w', encoding='utf-8') as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    rep['encode_seconds'] = round(enc_s, 3)
    rep['total_seconds'] = round(time.perf_counter() - t0, 3)
    man = {'index_format': 'basira-semantic-index-1', 'index_id': index_id, 'status': 'validating',
           'knowledge_release': kb.release_info(con).get('release_id'), 'knowledge_fingerprint': fp,
           'model': mcfg, 'embedding_dims': int(vecs.shape[1]), 'chunking': ccfg,
           'n_documents': len(enabled), 'n_documents_indexed': len({r['document_id'] for r in recs}),
           'n_chunks': len(recs), 'vector_dtype': 'float32', 'vector_normalization': 'l2',
           'similarity': 'dot product of L2-normalised vectors (= cosine)', 'creation_environment': environment(),
           'parent_index': {'index_id': old_man['index_id'], 'knowledge_release': old_man['knowledge_release'],
                            'knowledge_fingerprint': old_man['knowledge_fingerprint']['sha256']},
           'incremental_update': rep}
    atomic_write_text(out / 'index_manifest.json', json.dumps(man, ensure_ascii=False, indent=1))
    v = validate_index(out, con, require_complete=False)
    if not v['ok']:
        man['status'] = 'failed_validation'
        man['validation'] = v
        atomic_write_text(out / 'index_manifest.json', json.dumps(man, ensure_ascii=False, indent=1))
        raise BuildRefused(f'updated index failed validation: {v["failures"]}')
    man['files'] = {n: {'sha256': sha256_file(out / n), 'bytes': (out / n).stat().st_size}
                    for n in ('vectors.npy', 'chunks.jsonl')}
    man['index_size_bytes'] = sum(f['bytes'] for f in man['files'].values())
    man['validation'] = v
    man['status'] = 'complete'
    atomic_write_text(out / 'index_manifest.json', json.dumps(man, ensure_ascii=False, indent=1))
    atomic_write_text(out / 'SHA256SUMS', ''.join(f'{sha256_file(out / n)}  {n}\n' for n in
                                                  ('chunks.jsonl', 'index_manifest.json', 'vectors.npy')))
    rep['status'] = 'complete'
    rep['index_id'] = index_id
    return {'report': rep, 'index_dir': str(out)}
