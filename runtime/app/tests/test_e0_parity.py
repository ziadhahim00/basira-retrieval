"""E0 parity of query processing and real-release checks.

Needs (else skipped):
  BASIRA_E0_ROOT  frozen E0 code (the extracted basira-hackathon directory)
  BASIRA_DATA     data directory holding the real active release (read-only use)
"""
import json
import os
import sys
import unittest
from contextlib import closing
from pathlib import Path

from support import ROOT, sha256

from basira import contract, search
from basira import knowledge as K
from basira.engine import Engine

E0 = os.environ.get('BASIRA_E0_ROOT')
DATA = os.environ.get('BASIRA_DATA')
QUERIES = ROOT / 'tests' / 'data' / 'diagnostic_queries.jsonl'
EXTRA = ['', '   ', 'ما هل', '٢:٢٥٦', '2 / 256', '002:256', '1000:1', 'الصلاة والزكاة', 'إنّما الأعمالُ بالنيّات',
         '"quoted" OR NEAR(x)', 'a*', 'رحمٰن', 'ٱلرَّحْمَٰن', 'فالصلاة', 'والصلاة', 'abc DEF', '؟؟؟', 'x' * 50,
         ' '.join(f'كلمة{i}' for i in range(30))]


def e0_plan(core, prototype, query):
    """Re-derive E0's FTS expressions with E0's own normalize/STOP (logic of PrototypeKB.retrieve)."""
    import re
    normalized = core.normalize(query).translate(str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')).strip()
    words = list(dict.fromkeys(t for t in re.findall(r'\w+', normalized) if t not in prototype.STOP))[:20]
    if not words:
        words = list(dict.fromkeys(re.findall(r'\w+', normalized)))[:20]
    groups = []
    for w in words:
        alternatives = [w]
        if len(w) > 3:
            base = w[2:] if w.startswith('ال') else w
            if len(base) >= 3:
                alternatives.extend([base, 'ال' + base, 'وال' + base, 'فال' + base])
        groups.append('(' + ' OR '.join('"' + x + '"' for x in dict.fromkeys(alternatives)) + ')')
    ref = re.fullmatch(r'(\d{1,3})\s*[:/]\s*(\d{1,3})', normalized)
    return normalized, ' AND '.join(groups), ' OR '.join(groups), (int(ref[1]), int(ref[2])) if ref else None


@unittest.skipUnless(E0, 'BASIRA_E0_ROOT not set')
class TestQueryProcessingParity(unittest.TestCase):
    def test_same_rules_as_e0(self):
        sys.path.insert(0, E0)
        from basira_kb import core, prototype
        self.assertEqual(search.STOPWORDS, prototype.STOP)
        queries = [json.loads(x)['query'] for x in QUERIES.read_text(encoding='utf-8').splitlines() if x.strip()] + EXTRA
        for q in queries:
            with self.subTest(q=q[:40]):
                plan = search.plan_query(q)
                n, all_, any_, ref = e0_plan(core, prototype, q)
                self.assertEqual((plan.normalized, plan.all_terms or '', plan.any_term or '', plan.reference),
                                 (n, all_, any_, ref))
                text = q + ' ٰ ' + q
                self.assertEqual(search.search_text(text), core.normalize(text) + ' ' + core.normalize(text.replace('\u0670', 'ا')))


@unittest.skipUnless(DATA, 'BASIRA_DATA not set')
class TestRealRelease(unittest.TestCase):
    def setUp(self):
        self.engine = Engine(DATA)
        self.rid = self.engine.store.active_id()
        self.path = self.engine.store.db_path(self.rid)

    def test_counts_and_no_test_data(self):
        with closing(K.connect_readonly(self.path)) as db:
            c = K.counts(db)
            self.assertEqual((c['documents'], c['provenance'], c['uuid_identities']), (71837, 72793, 113))
            self.assertEqual({t: v['total'] for t, v in c['by_type'].items()},
                             {'quran_text': 6236, 'hadith_text': 46891, 'fatwa': 18710})
            self.assertEqual(c['manual_grades'], 0)
            self.assertEqual(c['sources'], ['src.binbaz', 'src.sunnah_com', 'src.tanzil'])
            self.assertEqual(c['types'], ['fatwa', 'hadith_text', 'quran_text'])
            self.assertEqual(db.execute("SELECT count(*) FROM documents WHERE source_key LIKE 'synthetic%' "
                                        "OR metadata LIKE '%synthetic_test_record%'").fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM provenance WHERE batch_id IS NOT NULL').fetchone()[0], 0)
            notice = json.loads(db.execute("SELECT record FROM sources WHERE source_id='src.tanzil'").fetchone()[0])
            bundled = (ROOT / 'assets' / 'TANZIL-NOTICE.txt').read_text(encoding='utf-8')
            self.assertIn('CHANGING IT IS NOT ALLOWED', notice['attribution_notice'])
            self.assertIn('Tanzil', bundled)
            self.assertIn('tanzil_copyright_notice', K.get_info(db, 'legacy_settings'))

    def test_retrieval_does_not_modify_release(self):
        before, mtime = sha256(self.path), self.path.stat().st_mtime_ns
        listing = sorted(os.listdir(self.path.parent))
        for q in [json.loads(x)['query'] for x in QUERIES.read_text(encoding='utf-8').splitlines() if x.strip()]:
            r = contract.call_tool(self.engine, 'search_knowledge', {'query': q, 'top_k': 20}, 'internal')
            if r['results']:
                v = self.engine.validate(r['retrieval_id'], [x['document_id'] for x in r['results']], 'internal')
                self.assertTrue(v['allowed'])
        self.assertEqual((sha256(self.path), self.path.stat().st_mtime_ns), (before, mtime))
        self.assertEqual(sorted(os.listdir(self.path.parent)), listing)


if __name__ == '__main__':
    unittest.main()
