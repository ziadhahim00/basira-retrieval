"""Shared test helpers. Tests never touch the real data directory: every test builds or copies a
small test knowledge base (a subset of the approved canonical export, copied unchanged) into a
temporary directory. Synthetic records are created only inside those temporary directories."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from basira import knowledge as K          # noqa: E402
from basira.releases import ReleaseStore   # noqa: E402

CANONICAL = Path(os.environ.get('BASIRA_CANONICAL_DIR', ROOT.parent.parent / 'canonical' / 'S0'))
_CACHE = {}


def require_canonical():
    if not (CANONICAL / 'documents.jsonl').is_file():
        raise unittest.SkipTest(f'canonical export not found at {CANONICAL} (set BASIRA_CANONICAL_DIR)')


def mini_canonical(target):
    """Copy a deterministic subset of the canonical export: Quran surahs 1-2, the first 250 hadith
    records, every UUID-identity hadith of bulugh (conflicting source keys), the first graded hadith
    records, and the first 150 fatwas. Records are copied byte-for-byte."""
    require_canonical()
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    keep, n_h, n_f, n_g = set(), 0, 0, 0
    with open(CANONICAL / 'documents.jsonl', encoding='utf-8') as src, \
            open(target / 'documents.jsonl', 'w', encoding='utf-8', newline='\n') as out:
        for line in src:
            d = json.loads(line)
            t, ok = d['material_type'], False
            if t == 'quran_text':
                ok = d['metadata']['surah_number'] <= 2
            elif t == 'hadith_text':
                if n_h < 250:
                    ok, n_h = True, n_h + 1
                elif d['identity']['method'] == 'uuid_fallback' and d['metadata']['collection'] == 'bulugh':
                    ok = True
                elif d['metadata']['grades'] and n_g < 60 and (n_g < 10 or d['metadata']['grades'][0]['original_grade']):
                    ok, n_g = True, n_g + 1
            elif t == 'fatwa' and n_f < 150:
                ok, n_f = True, n_f + 1
            if ok:
                keep.add(d['document_id'])
                out.write(line)
    for name in ('provenance.jsonl', 'identity_map.jsonl'):
        with open(CANONICAL / name, encoding='utf-8') as src, \
                open(target / name, 'w', encoding='utf-8', newline='\n') as out:
            for line in src:
                if json.loads(line)['document_id'] in keep:
                    out.write(line)
    for name in ('sources.json', 'snapshot_context.json'):
        shutil.copyfile(CANONICAL / name, target / name)
    return len(keep)


def test_store():
    """A fresh data directory holding a validated, active test release (built once, then copied)."""
    if 'base' not in _CACHE:
        base = Path(tempfile.mkdtemp(prefix='basira-test-base-'))
        mini_canonical(base / 'canonical')
        store = ReleaseStore(base / 'data')
        store.create(None, kind='initial_build',
                     from_scratch=lambda p, rid: K.build_from_canonical(base / 'canonical', p, rid))
        _CACHE['base'] = base
    work = Path(tempfile.mkdtemp(prefix='basira-test-'))
    shutil.copytree(_CACHE['base'] / 'data', work / 'data')
    return ReleaseStore(work / 'data')


def test_canonical():
    """The mini canonical export the test releases were built from."""
    test_store()
    return _CACHE['base'] / 'canonical'


def sha256(path):
    from basira_canonical.hashing import sha256_file
    return sha256_file(path)


def synthetic_hadith_record(key, text=None, **over):
    """A clearly synthetic hadith record for tests (never enters a real release)."""
    text = text if text is not None else 'نص اصطناعي للاختبار فقط ' + key
    rec = {'material_type': 'hadith_text', 'title': 'سجل اختبار اصطناعي ' + key, 'text': text,
           'source_id': 'src.sunnah_com', 'source_key': 'synthetic-test:' + key, 'reference': 'SYNTHETIC ' + key,
           'original_url': None, 'language': 'ar',
           'metadata': {'additional': {'synthetic_test_record': True}, 'book': None, 'chapter': None, 'closing': None,
                        'collection': 'synthetic', 'collection_name_ar': 'اختبار', 'grades': [],
                        'hadith_number': key, 'isnad': None, 'matn': None, 'matn_is_quotable': False,
                        'narrator': None, 'source_reference': None}}
    rec.update(over)
    return rec


def write_batch(path, records):
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        for r in records:
            fh.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + '\n')
    return path
