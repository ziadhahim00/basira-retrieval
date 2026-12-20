"""Embedding encoders: the real Hugging Face model (inference only) and a deterministic mock for unit tests.

Real model rules: pinned revision, local model cache, safetensors where the repository provides them,
trust_remote_code=False, model.eval(), torch.inference_mode(), float32, batch encoding, no training.
Inputs are never silently truncated: an input above the limit raises unless `allow_truncation` is set explicitly
(only C0 does that, and C0 has already cut the body to the limit, so nothing is actually cut here).
"""
import hashlib
import os
import time

import numpy as np


def l2_normalize(m):
    m = np.asarray(m, dtype=np.float32)
    n = np.linalg.norm(m, axis=-1, keepdims=True)
    n[n == 0] = 1.0
    return (m / n).astype(np.float32)


class MockEncoder:
    """Hash-seeded random unit vectors. NOT a semantic model: tests only."""

    def __init__(self, dims=8, max_length=32):
        from .chunking import WhitespaceTokenizer
        self.dims = dims
        self.tokenizer = WhitespaceTokenizer(max_length)
        self.cfg = {'model_id': 'mock', 'revision': 'mock', 'dims': dims, 'max_seq_length': max_length,
                    'query_prefix': 'query: ', 'passage_prefix': 'passage: ', 'normalize': True}

    def encode(self, texts, batch_size=32):
        out = []
        for t in texts:
            seed = int.from_bytes(hashlib.sha256(t.encode()).digest()[:8], 'little')
            out.append(np.random.default_rng(seed).standard_normal(self.dims))
        return l2_normalize(np.array(out).reshape(len(texts), self.dims))

    def encode_queries(self, queries):
        return self.encode([self.cfg['query_prefix'] + q for q in queries])


class HFEncoder:
    def __init__(self, model_cfg, cache_dir=None, device='cpu', threads=None, offline=True):
        if offline:
            # must be set before huggingface_hub / transformers are imported: pinned local cache only, and no
            # background safetensors auto-conversion download (observed in the BGE-M3 pilot, see the report)
            os.environ['HF_HUB_OFFLINE'] = '1'
            os.environ['TRANSFORMERS_OFFLINE'] = '1'
            os.environ['DISABLE_SAFETENSORS_CONVERSION'] = '1'
        import torch
        from transformers import AutoModel, AutoTokenizer
        from .chunking import HFTokenizer
        self.torch = torch
        self.cfg = model_cfg
        if model_cfg.get('trust_remote_code'):
            raise ValueError('trust_remote_code is not allowed without review')
        if threads:
            torch.set_num_threads(threads)
        t0 = time.perf_counter()
        kw = dict(revision=model_cfg['revision'], cache_dir=cache_dir, trust_remote_code=False)
        self.hf_tok = AutoTokenizer.from_pretrained(model_cfg['model_id'], **kw)
        use_st = model_cfg['weights_file'].endswith('.safetensors')
        self.model = AutoModel.from_pretrained(model_cfg['model_id'], use_safetensors=use_st,
                                               dtype=torch.float32, **kw)
        self.model.eval()
        self.model.to(device)
        self.device = device
        self.load_seconds = time.perf_counter() - t0
        self.max_length = min(model_cfg['max_seq_length'], self.hf_tok.model_max_length)
        self.tokenizer = HFTokenizer(self.hf_tok, self.max_length)
        self.dims = model_cfg['dims']
        hidden = self.model.config.hidden_size
        if hidden != self.dims:
            raise ValueError(f'model hidden size {hidden} != registry dims {self.dims}')

    def _pool(self, out, mask):
        h = out.last_hidden_state
        if self.cfg['pooling'] == 'mean':
            m = mask.unsqueeze(-1).to(h.dtype)
            return (h * m).sum(1) / m.sum(1).clamp(min=1e-9)
        if self.cfg['pooling'] == 'cls':
            return h[:, 0]
        raise ValueError(self.cfg['pooling'])

    def encode(self, texts, batch_size=32, allow_truncation=False, stats=None):
        """Encode in micro-batches sorted by length (order restored). Returns float32 L2-normalised (n, dims)."""
        torch = self.torch
        lens = self.tokenizer.count(texts)
        over = [i for i, n in enumerate(lens) if n > self.max_length]
        if over and not allow_truncation:
            raise OverflowError(f'{len(over)} inputs exceed {self.max_length} tokens (first index {over[0]})')
        order = sorted(range(len(texts)), key=lambda i: lens[i])
        out = np.zeros((len(texts), self.dims), dtype=np.float32)
        with torch.inference_mode():
            for s in range(0, len(order), batch_size):
                idx = order[s:s + batch_size]
                enc = self.hf_tok([texts[i] for i in idx], padding=True, truncation=True,
                                  max_length=self.max_length, return_tensors='pt').to(self.device)
                o = self.model(**enc)
                v = self._pool(o, enc['attention_mask'])
                if self.cfg['normalize']:
                    v = torch.nn.functional.normalize(v, p=2, dim=1)
                out[idx] = v.float().cpu().numpy()
        if stats is not None:
            stats['tokens'] = stats.get('tokens', 0) + int(sum(min(n, self.max_length) for n in lens))
            stats['truncated_inputs'] = stats.get('truncated_inputs', 0) + len(over)
        return out

    def encode_queries(self, queries, batch_size=32):
        return self.encode([self.cfg['query_prefix'] + q for q in queries], batch_size=batch_size)
