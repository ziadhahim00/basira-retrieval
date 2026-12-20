"""Resumable, checkpointed vector-index builder.

Layout of one index (never inside knowledge.db):
    semantic_indexes/<index_id>/
        index_manifest.json        status: planned -> building -> complete (only 'complete' can be loaded)
        chunks.jsonl               one record per vector, same order as vectors.npy
        vectors.npy                float32 (n_chunks, dims), L2-normalised
        SHA256SUMS
        build/plan.json            frozen build identity (model, revision, chunking, knowledge fingerprint, chunks sha)
        build/shards/shard_NNNNN.npy + .json   persistent per-batch checkpoints (removed after activation)
        build/progress.json

Resume: the same command again. The plan is re-derived and must match the stored plan exactly (model id + revision,
chunking config, knowledge fingerprint, chunk list sha256); every stored shard is verified (sha256 of the .npy, shape,
finite values, unit norms, digest of its input hashes) and only missing or corrupt shards are encoded.
"""
import hashlib
import json
import os
import platform
import resource
import sys
import time
from pathlib import Path

import numpy as np

from . import kb
from .chunking import Chunker, build_input, prepare_chunks

PUBLIC_CHUNK_FIELDS = ('chunk_id', 'document_id', 'material_type', 'chunk_index', 'n_chunks', 'char_start', 'char_end',
                       'token_count', 'body_tokens', 'text_tokens_total', 'truncated', 'notes', 'chunk_hash',
                       'document_text_hash', 'title_hash', 'embedding_input_hash', 'chunking_config_id')


class BuildRefused(RuntimeError):
    pass


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def atomic_write_text(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_save_npy(path, arr):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'wb') as f:
        np.save(f, arr)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def digest(hashes):
    h = hashlib.sha256()
    for x in hashes:
        h.update(x.encode())
        h.update(b'\n')
    return h.hexdigest()


def environment():
    env = {'python': sys.version.split()[0], 'platform': platform.platform(), 'cpu_count': os.cpu_count()}
    for m in ('numpy', 'torch', 'transformers', 'tokenizers'):
        try:
            env[m] = __import__(m).__version__
        except Exception:  # noqa
            pass
    return env


def default_index_id(model_cfg, chunk_cfg, fingerprint):
    return f"{model_cfg['key']}-{model_cfg['model_id'].split('/')[-1]}-{chunk_cfg['chunking_config_id']}-{fingerprint[:10]}"


def plan_chunks(con, encoder, model_cfg, chunk_cfg, docs=None):
    docs = docs if docs is not None else list(kb.iter_documents(con))
    chunker = Chunker(encoder.tokenizer, model_cfg, chunk_cfg)
    recs = prepare_chunks(chunker, docs)
    return docs, recs


def chunks_sha(recs):
    h = hashlib.sha256()
    for r in recs:
        h.update(json.dumps({k: r[k] for k in PUBLIC_CHUNK_FIELDS}, ensure_ascii=False, sort_keys=True).encode())
        h.update(b'\n')
    return h.hexdigest()


class Builder:
    def __init__(self, db_path, encoder, model_cfg, chunk_cfg, out_root, index_id=None, shard_size=2048,
                 batch_size=16, log=print):
        self.db_path = str(db_path)
        self.enc = encoder
        self.mcfg = model_cfg
        self.ccfg = chunk_cfg
        self.out_root = Path(out_root)
        self.shard_size = shard_size
        self.batch_size = batch_size
        self.log = log
        self.con = kb.open_ro(db_path)
        self.fp = kb.knowledge_fingerprint(self.con)
        self.release = kb.release_info(self.con).get('release_id')
        self.index_id = index_id or default_index_id(model_cfg, chunk_cfg, self.fp['sha256'])
        self.dir = self.out_root / self.index_id
        self.bdir = self.dir / 'build'
        self.sdir = self.bdir / 'shards'

    # ---------------------------------------------------------------- plan
    def _plan(self):
        t0 = time.perf_counter()
        docs, recs = plan_chunks(self.con, self.enc, self.mcfg, self.ccfg)
        plan = {
            'index_id': self.index_id,
            'model': {k: self.mcfg.get(k) for k in ('key', 'model_id', 'revision', 'dims', 'max_seq_length',
                                                     'pooling', 'normalize', 'query_prefix', 'passage_prefix')},
            'chunking': self.ccfg,
            'knowledge_release': self.release,
            'knowledge_fingerprint': self.fp,
            'n_documents': len(docs),
            'n_chunks': len(recs),
            'chunks_sha256': chunks_sha(recs),
            'shard_size': self.shard_size,
            'n_shards': (len(recs) + self.shard_size - 1) // self.shard_size,
        }
        return docs, recs, plan, time.perf_counter() - t0

    def _check_resume(self, plan):
        old = json.loads((self.bdir / 'plan.json').read_text(encoding='utf-8'))
        for key in ('model', 'chunking', 'knowledge_fingerprint', 'chunks_sha256', 'n_chunks', 'shard_size'):
            if old.get(key) != plan.get(key):
                raise BuildRefused(f'cannot resume {self.index_id}: stored plan differs in "{key}" '
                                   f'(model revision, chunking, knowledge release or chunk list changed). '
                                   f'Build a separate index instead.')

    # --------------------------------------------------------------- shards
    def _shard_paths(self, k):
        return self.sdir / f'shard_{k:05d}.npy', self.sdir / f'shard_{k:05d}.json'

    def verify_shard(self, k, recs):
        npy, meta = self._shard_paths(k)
        if not (npy.exists() and meta.exists()):
            return 'missing'
        try:
            m = json.loads(meta.read_text(encoding='utf-8'))
            s, e = k * self.shard_size, min((k + 1) * self.shard_size, len(recs))
            if m.get('status') != 'complete' or m['start'] != s or m['end'] != e:
                return 'corrupt:meta'
            if sha256_file(npy) != m['sha256']:
                return 'corrupt:sha256'
            v = np.load(npy, mmap_mode='r')
            if v.shape != (e - s, self.mcfg['dims']) or v.dtype != np.float32:
                return 'corrupt:shape'
            if not np.isfinite(v).all():
                return 'corrupt:nonfinite'
            if m['inputs_digest'] != digest([r['embedding_input_hash'] for r in recs[s:e]]):
                return 'corrupt:inputs'
        except Exception as ex:  # noqa
            return f'corrupt:{type(ex).__name__}'
        return 'ok'

    def _encode_shard(self, k, recs, docs_by_id):
        s, e = k * self.shard_size, min((k + 1) * self.shard_size, len(recs))
        inputs = []
        for r in recs[s:e]:
            inp = r.get('_input')
            if inp is None:
                d = docs_by_id[r['document_id']]
                inp = build_input(self.mcfg['passage_prefix'], d['title'], d['text'][r['char_start']:r['char_end']])
            if kb.sha256_text(inp) != r['embedding_input_hash']:
                raise BuildRefused(f'embedding input hash mismatch for chunk {r["chunk_id"]}')
            inputs.append(inp)
        t0 = time.perf_counter()
        st = {}
        v = self.enc.encode(inputs, batch_size=self.batch_size, stats=st) if hasattr(self.enc, 'hf_tok') \
            else self.enc.encode(inputs, batch_size=self.batch_size)
        dt = time.perf_counter() - t0
        v = np.ascontiguousarray(v, dtype=np.float32)
        if not np.isfinite(v).all():
            raise BuildRefused(f'non-finite vectors in shard {k}')
        npy, meta = self._shard_paths(k)
        atomic_save_npy(npy, v)
        atomic_write_text(meta, json.dumps({
            'status': 'complete', 'shard': k, 'start': s, 'end': e, 'sha256': sha256_file(npy),
            'inputs_digest': digest([r['embedding_input_hash'] for r in recs[s:e]]),
            'encode_seconds': round(dt, 3), 'tokens': st.get('tokens', sum(r['token_count'] for r in recs[s:e])),
            'documents': len({r['document_id'] for r in recs[s:e]}),
            'finished_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}))
        return dt, st.get('tokens', 0)

    # ---------------------------------------------------------------- run
    def run(self, max_shards=None, stop_after_seconds=None):
        """Build or resume. Returns a status dict. max_shards / stop_after_seconds stop early (resumable)."""
        t_start = time.perf_counter()
        man_path = self.dir / 'index_manifest.json'
        if man_path.exists() and json.loads(man_path.read_text(encoding='utf-8')).get('status') == 'complete':
            return {'status': 'already_complete', 'index_id': self.index_id}
        docs, recs, plan, plan_s = self._plan()
        self.sdir.mkdir(parents=True, exist_ok=True)
        resumed = (self.bdir / 'plan.json').exists()
        if resumed:
            self._check_resume(plan)
        else:
            atomic_write_text(self.bdir / 'plan.json', json.dumps(plan, ensure_ascii=False, indent=1))
            atomic_write_text(man_path, json.dumps({'index_id': self.index_id, 'status': 'building',
                                                    'knowledge_fingerprint': self.fp}, indent=1))
        docs_by_id = {d['document_id']: d for d in docs}
        progress_path = self.bdir / 'progress.json'
        prog = json.loads(progress_path.read_text()) if progress_path.exists() else {'sessions': []}
        for s_ in prog['sessions']:
            if s_.get('status') == 'running':      # a previous process died without finishing its session
                s_['status'] = 'interrupted'
        session = {'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'plan_seconds': round(plan_s, 2),
                   'verified_ok': 0, 'reencoded_corrupt': [], 'encoded': 0, 'encode_seconds': 0.0, 'tokens': 0}
        todo = []
        for k in range(plan['n_shards']):
            st = self.verify_shard(k, recs)
            if st == 'ok':
                session['verified_ok'] += 1
            else:
                if st.startswith('corrupt'):
                    session['reencoded_corrupt'].append({'shard': k, 'reason': st})
                    for p in self._shard_paths(k):
                        if p.exists():
                            p.unlink()
                todo.append(k)
        self.log(f'[{self.index_id}] chunks={len(recs)} shards={plan["n_shards"]} done={session["verified_ok"]} '
                 f'todo={len(todo)} corrupt={len(session["reencoded_corrupt"])} resumed={resumed}')
        stopped = False
        for i, k in enumerate(todo):
            if max_shards is not None and i >= max_shards:
                stopped = True
                break
            if stop_after_seconds is not None and time.perf_counter() - t_start > stop_after_seconds:
                stopped = True
                break
            dt, tok = self._encode_shard(k, recs, docs_by_id)
            session['encoded'] += 1
            session['encode_seconds'] += dt
            session['tokens'] += tok
            # persist after every shard so an abrupt kill (e.g. machine restart) keeps this session's statistics
            session['peak_rss_mb'] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
            atomic_write_text(progress_path, json.dumps({'sessions': prog['sessions'] + [dict(session, status='running')]},
                                                        indent=1))
            done = session['verified_ok'] + session['encoded']
            rate = session['encoded'] / max(session['encode_seconds'], 1e-9)
            eta = (plan['n_shards'] - done) / rate if rate else None
            self.log(f'[{self.index_id}] shard {k} {done}/{plan["n_shards"]} {dt:.1f}s '
                     f'{tok / max(dt, 1e-9):.0f} tok/s ETA {eta / 60 if eta else 0:.1f} min')
        session['peak_rss_mb'] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        session['ended_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        session['stopped_early'] = stopped
        session['status'] = 'stopped_early' if stopped else 'finished'
        prog['sessions'].append(session)
        atomic_write_text(progress_path, json.dumps(prog, indent=1))
        if stopped:
            return {'status': 'incomplete', 'index_id': self.index_id, 'session': session}
        return self.finalize(recs, plan, prog)

    def finalize(self, recs, plan, prog):
        """Concatenate verified shards, validate, then mark complete (activation)."""
        for k in range(plan['n_shards']):
            st = self.verify_shard(k, recs)
            if st != 'ok':
                raise BuildRefused(f'shard {k} not valid at finalization: {st}')
        dims = self.mcfg['dims']
        vec_tmp = self.dir / 'vectors.npy.tmp'
        mm = np.lib.format.open_memmap(vec_tmp, mode='w+', dtype=np.float32, shape=(len(recs), dims))
        for k in range(plan['n_shards']):
            npy, _ = self._shard_paths(k)
            s = k * self.shard_size
            v = np.load(npy)
            mm[s:s + len(v)] = v
        mm.flush()
        del mm
        os.replace(vec_tmp, self.dir / 'vectors.npy')
        with open(self.dir / 'chunks.jsonl.tmp', 'w', encoding='utf-8') as f:
            for r in recs:
                f.write(json.dumps({k: r[k] for k in PUBLIC_CHUNK_FIELDS}, ensure_ascii=False) + '\n')
        os.replace(self.dir / 'chunks.jsonl.tmp', self.dir / 'chunks.jsonl')
        sessions = prog['sessions']
        enc_s = sum(s['encode_seconds'] for s in sessions)
        tokens = sum(s['tokens'] for s in sessions)
        manifest = {
            'index_format': 'basira-semantic-index-1',
            'index_id': self.index_id,
            'status': 'validating',
            'knowledge_release': self.release,
            'knowledge_fingerprint': self.fp,
            'model': plan['model'],
            'embedding_dims': dims,
            'chunking': plan['chunking'],
            'n_documents': plan['n_documents'],
            'n_documents_indexed': len({r['document_id'] for r in recs}),
            'n_chunks': len(recs),
            'vector_dtype': 'float32',
            'vector_normalization': 'l2',
            'similarity': 'dot product of L2-normalised vectors (= cosine)',
            'chunks_sha256_plan': plan['chunks_sha256'],
            'creation_environment': environment(),
            'build': {'shards': plan['n_shards'], 'shard_size': self.shard_size, 'batch_size': self.batch_size,
                      'sessions': len(sessions), 'encode_seconds_total': round(enc_s, 1), 'tokens_encoded': tokens,
                      'chunks_per_second': round(len(recs) / enc_s, 2) if enc_s else None,
                      'documents_per_second': round(plan['n_documents'] / enc_s, 2) if enc_s else None,
                      'tokens_per_second': round(tokens / enc_s, 1) if enc_s else None,
                      'peak_rss_mb_max_session': max(s.get('peak_rss_mb', 0) for s in sessions),
                      'truncated_documents': sum(1 for r in recs if r['truncated']),
                      'corrupt_shards_reencoded': sum(len(s['reencoded_corrupt']) for s in sessions)},
        }
        atomic_write_text(self.dir / 'index_manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
        from .index import validate_index
        rep = validate_index(self.dir, self.con, require_complete=False)
        if not rep['ok']:
            manifest['status'] = 'failed_validation'
            manifest['validation'] = rep
            atomic_write_text(self.dir / 'index_manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
            raise BuildRefused(f'validation failed: {rep["failures"]}')
        files = {n: {'sha256': sha256_file(self.dir / n), 'bytes': (self.dir / n).stat().st_size}
                 for n in ('vectors.npy', 'chunks.jsonl')}
        manifest['files'] = files
        manifest['index_size_bytes'] = sum(f['bytes'] for f in files.values())
        manifest['validation'] = rep
        manifest['status'] = 'complete'
        manifest['completed_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        atomic_write_text(self.dir / 'index_manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
        sums = ''.join(f'{sha256_file(self.dir / n)}  {n}\n' for n in ('chunks.jsonl', 'index_manifest.json',
                                                                       'vectors.npy'))
        atomic_write_text(self.dir / 'SHA256SUMS', sums)
        for p in sorted(self.sdir.glob('shard_*')):
            p.unlink()
        self.sdir.rmdir()
        return {'status': 'complete', 'index_id': self.index_id, 'manifest': manifest}
