"""Small I/O helpers. Only the DEV query file is ever opened; any path naming the test split is refused."""
import hashlib
import json
from pathlib import Path

from . import paths


def read_jsonl(p):
    with open(p, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def write_jsonl(p, rows):
    p = Path(p)
    tmp = p.with_suffix(p.suffix + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    tmp.replace(p)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def dev_queries(path=None):
    path = Path(path or paths.DEV_QUERIES)
    if 'test' in path.name:
        raise PermissionError('refused: the test split is sealed; only queries_dev.jsonl may be read')
    qs = read_jsonl(path)
    if len(qs) != 56 or any(q['split'] != 'dev' for q in qs):
        raise ValueError('unexpected dev file')
    return qs


def query_texts(path=None):
    """Retrieval-side view of the dev queries: (query_id, text) ONLY. Category, answerability, expected evidence and
    information need are evaluation labels and are never passed to the retrieval code (tested)."""
    return [(q['query_id'], q['query']) for q in dev_queries(path)]
