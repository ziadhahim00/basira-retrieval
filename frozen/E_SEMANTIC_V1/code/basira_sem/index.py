"""Index validation and exact dense retrieval (NumPy, memory-mapped vectors).

Retrieval (Dense-only; no BM25, no fusion, no reranking, no abstention):
  1. encode the query ("query: " prefix for E5), L2-normalise;
  2. score every chunk: dot product with the normalised chunk vectors (= cosine), in blocks over a memmap;
  3. document score = max over its chunks (np.maximum.reduceat; chunks of a document are contiguous);
  4. material-type filter and disabled-document exclusion applied BEFORE top-k selection;
  5. top-k documents (each document once) + the best chunk that explains the match;
  6. evidence loaded from knowledge.db (read-only) and validated: exists, enabled, sha256(text) == text_hash.
"""
import json
import time
from pathlib import Path

import numpy as np

from . import kb


class IndexRefused(RuntimeError):
    pass


def _read_manifest(index_dir):
    p = Path(index_dir) / 'index_manifest.json'
    if not p.exists():
        raise IndexRefused(f'no index_manifest.json in {index_dir}')
    return json.loads(p.read_text(encoding='utf-8'))


def validate_index(index_dir, con=None, require_complete=True, check_files=True):
    """Full integrity check. Returns {'ok': bool, 'failures': [...], 'checks': {...}}."""
    index_dir = Path(index_dir)
    fails, checks = [], {}
    man = _read_manifest(index_dir)
    if require_complete and man.get('status') != 'complete':
        fails.append(f'status is {man.get("status")!r}, not complete')
    if check_files and man.get('status') == 'complete':
        from .builder import sha256_file
        for n, f in man.get('files', {}).items():
            if sha256_file(index_dir / n) != f['sha256']:
                fails.append(f'file fingerprint mismatch: {n}')
    vecs = np.load(index_dir / 'vectors.npy', mmap_mode='r')
    with open(index_dir / 'chunks.jsonl', encoding='utf-8') as f:
        chunks = [json.loads(l) for l in f]
    dims = man['embedding_dims']
    checks['vectors_shape'] = list(vecs.shape)
    if vecs.dtype != np.float32:
        fails.append(f'dtype {vecs.dtype}')
    if vecs.ndim != 2 or vecs.shape[1] != dims:
        fails.append(f'dimension mismatch {vecs.shape} vs {dims}')
    if vecs.shape[0] != len(chunks) or len(chunks) != man['n_chunks']:
        fails.append(f'count mismatch vectors={vecs.shape[0]} chunks={len(chunks)} manifest={man["n_chunks"]}')
    nonfinite, norm_dev = 0, 0.0
    for s in range(0, vecs.shape[0], 65536):
        b = np.asarray(vecs[s:s + 65536])
        nonfinite += int((~np.isfinite(b)).sum())
        if np.isfinite(b).all() and len(b):
            norm_dev = max(norm_dev, float(np.abs(np.linalg.norm(b, axis=1) - 1).max()))
    checks['nonfinite_values'] = nonfinite
    checks['max_norm_deviation'] = norm_dev
    if nonfinite:
        fails.append(f'{nonfinite} NaN/Inf values')
    if norm_dev > 1e-3:
        fails.append(f'L2 norms deviate from 1 by {norm_dev}')
    ids = [c['chunk_id'] for c in chunks]
    checks['duplicate_chunk_ids'] = len(ids) - len(set(ids))
    if checks['duplicate_chunk_ids']:
        fails.append('duplicate chunk ids')
    cfg_ids = {c['chunking_config_id'] for c in chunks}
    if cfg_ids != {man['chunking']['chunking_config_id']}:
        fails.append(f'chunks from other chunking configs: {sorted(cfg_ids)}')
    # contiguity: chunk_index 0..n-1 per document, documents contiguous
    seen, prev = set(), None
    for c in chunks:
        if c['document_id'] != prev:
            if c['document_id'] in seen:
                fails.append(f'document chunks not contiguous: {c["document_id"]}')
                break
            seen.add(c['document_id'])
            expect = 0
            prev = c['document_id']
        if c['chunk_index'] != expect:
            fails.append(f'chunk_index gap in {c["document_id"]}')
            break
        expect += 1
    checks['documents_in_index'] = len(seen)
    if con is not None:
        fp = kb.knowledge_fingerprint(con)
        checks['knowledge_fingerprint_matches'] = fp['sha256'] == man['knowledge_fingerprint']['sha256']
        if not checks['knowledge_fingerprint_matches']:
            fails.append('knowledge fingerprint differs from the index (release mismatch)')
        docs = {r['document_id']: r for r in con.execute(
            'SELECT document_id, text_hash, enabled, length(text) AS n, title FROM documents')}
        missing = disabled = stale = bad_off = 0
        for c in chunks:
            d = docs.get(c['document_id'])
            if d is None:
                missing += 1
                continue
            if not d['enabled']:
                disabled += 1
            if d['text_hash'] != c['document_text_hash'] or kb.sha256_text(d['title'] or '') != c['title_hash']:
                stale += 1
            if not (0 <= c['char_start'] <= c['char_end'] <= d['n']):
                bad_off += 1
        enabled_docs = {k for k, d in docs.items() if d['enabled']}
        checks.update({'chunks_with_missing_document': missing, 'chunks_of_disabled_documents': disabled,
                       'stale_chunks_other_release': stale, 'invalid_offsets': bad_off,
                       'enabled_documents_not_indexed': len(enabled_docs - seen)})
        for k in ('chunks_with_missing_document', 'chunks_of_disabled_documents', 'stale_chunks_other_release',
                  'invalid_offsets', 'enabled_documents_not_indexed'):
            if checks[k]:
                fails.append(f'{k}: {checks[k]}')
    return {'ok': not fails, 'failures': fails, 'checks': checks}


class SemanticIndex:
    """A loaded, verified index bound to one knowledge.db connection and one encoder."""

    def __init__(self, index_dir, con, encoder=None, verify='fast', block_rows=65536, in_memory=True):
        self.dir = Path(index_dir)
        self.con = con
        self.enc = encoder
        self.block = block_rows
        man = _read_manifest(self.dir)
        if man.get('status') != 'complete':
            raise IndexRefused(f'index {self.dir.name} is not complete (status={man.get("status")!r}); refusing')
        fp = kb.knowledge_fingerprint(con)
        if fp['sha256'] != man['knowledge_fingerprint']['sha256']:
            raise IndexRefused(f'index {self.dir.name} was built for knowledge fingerprint '
                               f'{man["knowledge_fingerprint"]["sha256"][:12]}… (release {man["knowledge_release"]}); '
                               f'the open knowledge.db has {fp["sha256"][:12]}…. Build or update a compatible index.')
        if encoder is not None and getattr(encoder, 'cfg', {}).get('model_id') not in (man['model']['model_id'], 'mock'):
            raise IndexRefused('encoder model differs from the index model')
        if encoder is not None and encoder.cfg.get('revision') not in (man['model']['revision'], 'mock'):
            raise IndexRefused('encoder model revision differs from the index revision')
        if verify == 'full':
            rep = validate_index(self.dir, con)
            if not rep['ok']:
                raise IndexRefused(f'index validation failed: {rep["failures"]}')
        self.manifest = man
        mm = np.load(self.dir / 'vectors.npy', mmap_mode='r')
        self.vectors = np.ascontiguousarray(mm) if in_memory else mm
        with open(self.dir / 'chunks.jsonl', encoding='utf-8') as f:
            self.chunks = [json.loads(l) for l in f]
        if len(self.chunks) != self.vectors.shape[0]:
            raise IndexRefused('vector / chunk count mismatch')
        doc_ids, starts, types = [], [], []
        for i, c in enumerate(self.chunks):
            if not doc_ids or c['document_id'] != doc_ids[-1]:
                doc_ids.append(c['document_id'])
                starts.append(i)
                types.append(c['material_type'])
        self.doc_ids = doc_ids
        self.doc_starts = np.array(starts, dtype=np.int64)
        self.doc_ends = np.append(self.doc_starts[1:], len(self.chunks))
        self.doc_types = np.array(types)
        self.doc_pos = {d: i for i, d in enumerate(doc_ids)}
        enabled = kb.enabled_ids(con)
        self.enabled_mask = np.array([d in enabled for d in doc_ids])

    # ----------------------------------------------------------- scoring
    def chunk_scores(self, qv):
        out = np.empty(self.vectors.shape[0], dtype=np.float32)
        for s in range(0, self.vectors.shape[0], self.block):
            out[s:s + self.block] = self.vectors[s:s + self.block] @ qv
        return out

    def doc_scores(self, cs):
        return np.maximum.reduceat(cs, self.doc_starts)

    def rank(self, qv, k=10, types=None, exclude_ids=None, timings=None):
        t = time.perf_counter()
        cs = self.chunk_scores(np.asarray(qv, dtype=np.float32))
        t1 = time.perf_counter()
        ds = self.doc_scores(cs)
        mask = self.enabled_mask.copy()
        if types:
            mask &= np.isin(self.doc_types, list(types))
        if exclude_ids:
            for d in exclude_ids:
                if d in self.doc_pos:
                    mask[self.doc_pos[d]] = False
        ds = np.where(mask, ds, -np.inf)
        n_ok = int(mask.sum())
        k = min(k, n_ok)
        if k <= 0:
            top = np.array([], dtype=np.int64)
        else:
            top = np.argpartition(-ds, k - 1)[:k]
            top = top[np.lexsort((top, -ds[top]))]          # score desc, then index order (deterministic ties)
        res = []
        for di in top:
            a, b = self.doc_starts[di], self.doc_ends[di]
            best = int(a + np.argmax(cs[a:b]))
            res.append({'document_id': self.doc_ids[di], 'score': float(ds[di]), 'best_chunk': best,
                        'best_chunk_index': self.chunks[best]['chunk_index'], 'n_chunks': int(b - a),
                        'material_type': str(self.doc_types[di])})
        if timings is not None:
            timings['similarity_ms'] = (t1 - t) * 1000
            timings['aggregation_ms'] = (time.perf_counter() - t1) * 1000
        return res

    def encode_query(self, query, timings=None):
        t = time.perf_counter()
        if hasattr(self.enc, 'hf_tok'):
            tok = self.enc.hf_tok([self.enc.cfg['query_prefix'] + query], truncation=True,
                                  max_length=self.enc.max_length)
            t1 = time.perf_counter()
        else:
            t1 = t
        qv = self.enc.encode_queries([query])[0]
        if timings is not None:
            timings['query_tokenization_ms'] = (t1 - t) * 1000
            timings['query_embedding_ms'] = (time.perf_counter() - t1) * 1000
            timings['query_tokens'] = len(tok['input_ids'][0]) if hasattr(self.enc, 'hf_tok') else None
        return qv

    def load_evidence(self, results):
        docs = kb.get_documents(self.con, [r['document_id'] for r in results])
        out = []
        for r in results:
            d = docs.get(r['document_id'])
            if d is None or not d['enabled']:
                raise IndexRefused(f'evidence {r["document_id"]} missing or disabled')
            if kb.sha256_text(d['text']) != d['text_hash']:
                raise IndexRefused(f'evidence {r["document_id"]} text hash mismatch')
            c = self.chunks[r['best_chunk']]
            out.append(dict(r, title=d['title'], text=d['text'], reference=d['reference'], source_id=d['source_id'],
                            original_url=d['original_url'], text_hash=d['text_hash'],
                            best_chunk_span=[c['char_start'], c['char_end']],
                            best_chunk_text=d['text'][c['char_start']:c['char_end']]))
        return out

    def search(self, query, k=10, types=None, with_evidence=True):
        tm = {}
        t0 = time.perf_counter()
        qv = self.encode_query(query, tm)
        res = self.rank(qv, k=k, types=types, timings=tm)
        if with_evidence:
            t = time.perf_counter()
            res = self.load_evidence(res)
            tm['evidence_ms'] = (time.perf_counter() - t) * 1000
        tm['end_to_end_ms'] = (time.perf_counter() - t0) * 1000
        return {'results': res, 'timings': tm, 'index_id': self.manifest['index_id']}
