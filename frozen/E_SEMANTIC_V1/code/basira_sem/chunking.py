"""Document preparation and chunking (C0 / C1 / C2), material-aware, with exact token accounting.

Embedding input (derived, never written back to knowledge.db):
    <prefix><title>\\n<chunk body>
`char_start` / `char_end` always refer to the ORIGINAL document `text` (not to the derived input, which also holds the
prefix and the title). The body is exactly text[char_start:char_end]. No normalisation is applied to the text.

Every produced input is re-tokenized with the real tokenizer and checked against the model limit; truncation only
happens in C0 and is recorded per document (`truncated`, `text_tokens_total`, `text_tokens_kept`).
"""
import hashlib
import re

from .kb import sha256_text

PARA_OR_SENT = re.compile(r'\n\s*\n|\n|(?<=[.!?\u061F\u06D4])\s+')


class HFTokenizer:
    """Thin wrapper around a Hugging Face fast tokenizer (offset mapping required)."""

    def __init__(self, tok, max_length):
        if not getattr(tok, 'is_fast', False):
            raise ValueError('a fast tokenizer with offset mapping is required')
        self.tok = tok
        self.max_length = max_length
        self.n_special = len(tok('', add_special_tokens=True)['input_ids'])

    def offsets(self, texts):
        enc = self.tok(texts, add_special_tokens=False, return_offsets_mapping=True)
        return [[tuple(o) for o in om] for om in enc['offset_mapping']]

    def count(self, texts):
        """Token counts WITH special tokens, no truncation."""
        enc = self.tok(texts, add_special_tokens=True, truncation=False)
        return [len(x) for x in enc['input_ids']]


class WhitespaceTokenizer:
    """Deterministic mock tokenizer for unit tests: one token per non-space run, 2 special tokens."""

    def __init__(self, max_length=32):
        self.max_length = max_length
        self.n_special = 2

    def offsets(self, texts):
        return [[(m.start(), m.end()) for m in re.finditer(r'\S+', t)] for t in texts]

    def count(self, texts):
        return [len(re.findall(r'\S+', t)) + 2 for t in texts]


def build_input(prefix, title, body):
    title = (title or '').strip()
    return f'{prefix}{title}\n{body}' if title else f'{prefix}{body}'


def chunk_id(config_id, document_id, char_start, char_end):
    return hashlib.sha256(f'{config_id}\x1f{document_id}\x1f{char_start}\x1f{char_end}'.encode()).hexdigest()[:32]


def _windows(n, size, overlap):
    """Token windows [s, e) covering 0..n."""
    if n <= size:
        return [(0, n)]
    step = max(1, size - overlap)
    out, s = [], 0
    while True:
        e = min(s + size, n)
        out.append((s, e))
        if e >= n:
            return out
        s += step


def _units(text, offs):
    """Sentence/paragraph units as token index ranges [a, b)."""
    bounds = [0]
    for m in PARA_OR_SENT.finditer(text):
        bounds.append(m.end())
    bounds.append(len(text) + 1)
    units, ti = [], 0
    for k in range(len(bounds) - 1):
        a = ti
        while ti < len(offs) and offs[ti][0] < bounds[k + 1]:
            ti += 1
        if ti > a:
            units.append((a, ti))
    return units


def _pack_units(units, size, overlap):
    """Greedy packing of whole units into token ranges <= size, overlapping by whole trailing units <= overlap.
    Units longer than size are split into token windows."""
    flat = []
    for a, b in units:
        if b - a > size:
            flat.extend((a + s, a + e) for s, e in _windows(b - a, size, overlap))
        else:
            flat.append((a, b))
    out, i = [], 0
    while i < len(flat):
        j, tokens = i, 0
        while j < len(flat) and (tokens + flat[j][1] - flat[j][0] <= size or j == i):
            tokens += flat[j][1] - flat[j][0]
            j += 1
        out.append((flat[i][0], flat[j - 1][1]))
        if j >= len(flat):
            break
        k, ov = j, 0
        while k - 1 > i and ov + flat[k - 1][1] - flat[k - 1][0] <= overlap:
            k -= 1
            ov += flat[k][1] - flat[k][0]
        i = k if k > i else j
    return out


class Chunker:
    def __init__(self, tokenizer, model_cfg, chunk_cfg):
        self.tk = tokenizer
        self.prefix = model_cfg['passage_prefix']
        self.max_len = min(model_cfg['max_seq_length'], tokenizer.max_length)
        self.cfg = chunk_cfg
        self.config_id = chunk_cfg['chunking_config_id']

    def _header_budget(self, titles):
        hdr = self.tk.count([build_input(self.prefix, t, '') for t in titles])
        return [self.max_len - h for h in hdr]   # h already includes the special tokens

    def chunk_documents(self, docs):
        """docs: list of dicts with document_id, material_type, title, text, text_hash. Returns chunk records
        (without vectors), in document order then chunk order."""
        offs_all = self.tk.offsets([d['text'] for d in docs])
        budgets = self._header_budget([d['title'] for d in docs])
        records = []
        for d, offs, budget in zip(docs, offs_all, budgets):
            if budget < 16:
                raise ValueError(f'title+prefix leave only {budget} tokens for {d["document_id"]}')
            records.extend(self._chunk_one(d, offs, budget))
        self._verify_lengths(records, docs)
        return records

    def _ranges(self, d, offs, budget):
        n = len(offs)
        kind = self.cfg['kind']
        notes = []
        if kind == 'document':
            if n <= budget:
                return [(0, n)], notes
            notes.append('truncated_at_model_limit')
            return [(0, budget)], notes
        size = min(self.cfg['target_tokens'], budget)
        overlap = self.cfg['overlap_tokens']
        if d['material_type'] == 'quran_text':
            # a verse is an independent unit: never split if it fits the model; never merged with other verses
            if n <= budget:
                return [(0, n)], notes
            notes.append('quran_verse_exceeds_model_limit_split')
            return _windows(n, budget, overlap), notes
        if n <= size:
            return [(0, n)], notes
        if kind == 'token':
            return _windows(n, size, overlap), notes
        return _pack_units(_units(d['text'], offs), size, overlap), notes

    def _chunk_one(self, d, offs, budget):
        text = d['text']
        if not offs:
            ranges, notes = [(0, 0)], ['empty_text']
        else:
            ranges, notes = self._ranges(d, offs, budget)
        out = []
        for idx, (a, b) in enumerate(ranges):
            if offs:
                cs, ce = offs[a][0], offs[b - 1][1]
            else:
                cs, ce = 0, 0
            body = text[cs:ce]
            inp = build_input(self.prefix, d['title'], body)
            out.append({
                'chunk_id': chunk_id(self.config_id, d['document_id'], cs, ce),
                'document_id': d['document_id'],
                'material_type': d['material_type'],
                'chunk_index': idx,
                'n_chunks': len(ranges),
                'char_start': cs,
                'char_end': ce,
                'body_tokens': b - a,
                'text_tokens_total': len(offs),
                'truncated': 'truncated_at_model_limit' in notes,
                'notes': notes,
                'chunk_hash': sha256_text(body),
                'document_text_hash': d['text_hash'],
                'title_hash': sha256_text(d['title'] or ''),
                'embedding_input_hash': sha256_text(inp),
                'chunking_config_id': self.config_id,
                '_input': inp,
            })
        return out

    def _verify_lengths(self, records, docs):
        counts = self.tk.count([r['_input'] for r in records])
        for r, c in zip(records, counts):
            r['token_count'] = c
            if c > self.max_len:
                # tokenization of the concatenation differs from the parts: shrink the body and re-check
                raise OverflowError(f'{r["document_id"]}#{r["chunk_index"]}: {c} tokens > {self.max_len}')


def prepare_chunks(chunker, docs, batch=512, shrink_retries=8):
    """Chunk docs in batches; on a rare OverflowError, re-chunk that document with a smaller budget."""
    out = []
    for i in range(0, len(docs), batch):
        part = docs[i:i + batch]
        try:
            out.extend(chunker.chunk_documents(part))
        except OverflowError:
            for d in part:
                out.extend(_chunk_single_with_shrink(chunker, d, shrink_retries))
    return out


def _chunk_single_with_shrink(chunker, d, retries):
    offs = chunker.tk.offsets([d['text']])[0]
    budget = chunker._header_budget([d['title']])[0]
    for k in range(retries):
        recs = chunker._chunk_one(d, offs, budget - 4 * k)
        counts = chunker.tk.count([r['_input'] for r in recs])
        if max(counts) <= chunker.max_len:
            for r, c in zip(recs, counts):
                r['token_count'] = c
                if k:
                    r['notes'] = r['notes'] + [f'budget_shrunk_by_{4 * k}']
            return recs
    raise OverflowError(f'cannot fit {d["document_id"]} under the model limit')
