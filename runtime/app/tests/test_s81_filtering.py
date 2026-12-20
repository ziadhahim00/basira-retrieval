"""S8.1: material-type filter during candidate generation (E_LEXICAL_V2 / E_HYBRID_V2) and the reference / filter
conflict. Test stores only (a byte-identical subset of the approved export); hybrid tests need the pinned model."""
import unittest

from support import test_store
import sprint8_support as S8

from basira import contract
from basira import knowledge as K
from basira.engine import Engine
from basira.engines import frozen_modules
from basira.filtered import filtered_engine_class, reference_types

TYPES = ('fatwa', 'hadith_text', 'quran_text')


def search(eng, query, **kw):
    r = contract.call_tool(eng, 'search_knowledge', dict({'query': query}, **kw), 'internal')
    contract.check(r, contract.RETRIEVE_RESPONSE)
    return r


def ids(r):
    return [x['document_id'] for x in r['results']]


class TestLexicalV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = test_store()
        cls.engine = Engine(cls.store.root)
        cls.db_path = cls.store.db_path(cls.store.active_id())
        _, _, cls.adapters = frozen_modules()

    def test_unfiltered_is_v1_and_frozen(self):
        frozen = self.adapters.LexicalAdapter(self.db_path, 'D')
        for q in ('الصلاة', 'الرحمن الرحيم', 'بسم الله', '1:1', 'صحيح البخاري رقم 1', 'الصبر على البلاء'):
            r = search(self.engine, q, top_k=20, engine='lexical')
            self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']), ('E_LEXICAL_V1', None))
            self.assertEqual(ids(r), frozen.search_frozen(q, 20)['ranked_ids'], q)

    def test_subclass_without_types_equals_frozen_engine(self):
        """The V2 class with no filter is the frozen engine (same candidates, same order) for every strategy step."""
        v2 = filtered_engine_class()(self.db_path, self.adapters.LEXICAL_V1_CONFIG)
        v1 = self.adapters.LexicalAdapter(self.db_path, 'D').engine
        for q in ('الصلاة', 'الرحمن الرحيم', '1:1', '2:999', 'صحيح البخاري رقم 1', 'من'):
            a, b = v1.candidates(q), v2.candidates(q)
            self.assertEqual((a[0], [r['document_id'] for r in a[1]]), (b[0], [r['document_id'] for r in b[1]]), q)

    def test_filtered_uses_v2_and_only_requested_types(self):
        for types in (['quran_text'], ['hadith_text'], ['fatwa'], ['hadith_text', 'quran_text'], list(TYPES)):
            r = search(self.engine, 'الله', top_k=20, engine='lexical', material_types=types)
            self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']),
                             ('E_LEXICAL_V2', 'candidate_generation'))
            self.assertTrue(r['results'], types)
            self.assertLessEqual({x['material_type'] for x in r['results']}, set(types))

    def test_filter_applied_before_the_candidate_limit(self):
        """With a candidate limit smaller than the number of matching rows of other types, the V1 post-ranking filter
        loses every row of the small type; V2 keeps them because the limit applies to rows of the requested type."""
        cfg = dict(self.adapters.LEXICAL_V1_CONFIG, candidate_limit=3)
        _, evidence, _ = frozen_modules()
        from basira_exp.engine import ExperimentalEngine
        v1 = ExperimentalEngine(self.db_path, cfg)
        v2 = filtered_engine_class()(self.db_path, cfg)
        found = 0
        for q in ('الله', 'الرحمن', 'قال'):
            for t in TYPES:
                v2.types = [t]
                rows1 = [r for r in v1.candidates(q)[1] if r['material_type'] == t]
                rows2 = v2.candidates(q)[1]
                self.assertTrue(all(r['material_type'] == t for r in rows2))
                self.assertGreaterEqual(len(rows2), len(rows1))
                # same ranking rule: rows kept by both keep their relative order
                common = [r['document_id'] for r in rows2 if r['document_id'] in {x['document_id'] for x in rows1}]
                self.assertEqual(common, [r['document_id'] for r in rows1])
                found += len(rows2) > len(rows1)
        self.assertGreater(found, 0)

    def test_future_material_type_is_generic(self):
        v2 = filtered_engine_class()(self.db_path, self.adapters.LEXICAL_V1_CONFIG)
        v2.types = ['future_type_not_in_release']
        self.assertEqual(v2.candidates('الله')[1], [])
        v2.types = ['future_type_not_in_release', 'quran_text']
        self.assertTrue(v2.candidates('الله')[1])
        with self.assertRaises(Exception):          # the API still accepts only registered types
            search(self.engine, 'الله', engine='lexical', material_types=['future_type_not_in_release'])

    def test_reference_type_mismatch(self):
        cases = [('1:1', ['hadith_text']), ('1:1', ['fatwa', 'hadith_text']), ('سورة الفاتحة آية 2', ['fatwa']),
                 ('صحيح البخاري رقم 1', ['quran_text']), ('البخاري رقم 3', ['fatwa', 'quran_text']),
                 ('2:999', ['hadith_text']), ('البخاري رقم 99999', ['quran_text'])]
        for q, t in cases:
            r = search(self.engine, q, engine='lexical', material_types=t)
            self.assertEqual((r['status'], r['results'], r['ranking']['method'], r['reference']['status']),
                             ('no_evidence', [], 'reference_type_mismatch', 'type_mismatch'), (q, t))
            self.assertEqual(r['reference']['requested_material_types'], sorted(t))
            self.assertTrue(r['reference']['detail'])

    def test_valid_reference_with_filter_unchanged(self):
        for q, t, target in (('1:1', ['quran_text'], 'quran:1:1'), ('سورة الفاتحة آية 2', ['quran_text', 'fatwa'], 'quran:1:2'),
                             ('صحيح البخاري رقم 1', ['hadith_text'], 'hadith:sunnah.com:bukhari:1')):
            unf = search(self.engine, q, engine='lexical', top_k=1)
            r = search(self.engine, q, engine='lexical', material_types=t, top_k=10)
            self.assertEqual((ids(r)[0], r['reference']['status']), (target, 'resolved'), q)
            self.assertEqual(ids(unf), [target])
            self.assertLessEqual({x['material_type'] for x in r['results']}, set(t))
        for q, t in (('2:999', ['quran_text']), ('البخاري رقم 99999', ['hadith_text'])):
            r = search(self.engine, q, engine='lexical', material_types=t)
            self.assertEqual((r['results'], r['reference']['status']), ([], 'not_found'))

    def test_reference_types_helper(self):
        db = K.connect_readonly(self.db_path)
        self.assertEqual(reference_types(db, {'kind': 'quran'}, 'resolved', 'quran:1:1'), {'quran_text'})
        self.assertEqual(reference_types(db, {'kind': 'quran'}, 'not_found', None), {'quran_text'})
        self.assertEqual(reference_types(db, {'kind': 'hadith'}, 'not_found', None), {'hadith_text'})
        self.assertEqual(reference_types(db, {'kind': 'hadith'}, 'ambiguous', ['hadith:sunnah.com:bukhari:1']),
                         {'hadith_text'})

    def test_product_code_equals_frozen_v2_snapshots(self):
        from basira.engines import FROZEN
        code = (S8.ROOT / 'basira' / 'filtered.py').read_bytes()
        for eid in ('E_LEXICAL_V2', 'E_HYBRID_V2', 'E_SEMANTIC_V2'):
            self.assertEqual((FROZEN / eid / 'code' / 'filtered.py').read_bytes(), code, eid)

    def test_types_reset_after_each_call(self):
        search(self.engine, 'الله', engine='lexical', material_types=['quran_text'])
        self.assertIsNone(self.engine.engines._lexical_v2.engine.types)
        r = search(self.engine, 'الله', engine='lexical', top_k=20)
        self.assertEqual(r['engine']['engine_id'], 'E_LEXICAL_V1')
        self.assertGreater(len({x['material_type'] for x in r['results']}), 1)


class TestHybridV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = S8.semantic_test_store()
        cls.engine = Engine(cls.store.root)

    def test_hybrid_filter_and_conflict(self):
        r = search(self.engine, 'الرحمن الرحيم', top_k=10, engine='hybrid', material_types=['quran_text'])
        self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']), ('E_HYBRID_V2', 'candidate_generation'))
        self.assertTrue(r['results'])
        self.assertEqual({x['material_type'] for x in r['results']}, {'quran_text'})
        r = search(self.engine, 'الرحمن الرحيم', top_k=10, engine='hybrid')
        self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']), ('E_HYBRID_V1', None))
        r = search(self.engine, '1:1', engine='hybrid', material_types=['hadith_text'])
        self.assertEqual((r['results'], r['reference']['status'], r['engine']['route'], r['engine']['semantic_invoked']),
                         ([], 'type_mismatch', 'reference_failed', False))
        r = search(self.engine, '1:1', engine='hybrid', material_types=['quran_text'])
        self.assertEqual((ids(r)[0], r['engine']['route']), ('quran:1:1', 'lexical_only'))
        self.assertIsNone(self.engine.engines._hybrid_v2.semantic.types)

    def test_semantic_v2_reference_guard(self):
        """E_SEMANTIC_V2: ordinary queries keep the E_SEMANTIC_V1 ranking; references are handled before the model."""
        es = self.engine.engines
        _, evidence, _ = frozen_modules()
        for q, t in (('الرحمن الرحيم', ['hadith_text']), ('بسم الله', []), ('الصلاة', ['fatwa', 'quran_text'])):
            r = search(self.engine, q, top_k=5, engine='semantic', material_types=t)
            self.assertEqual((r['engine']['engine_id'], r['engine']['route'], r['reference']),
                             ('E_SEMANTIC_V2', 'semantic', {'detected': False, 'status': None}))
            sem = es.semantic()
            ranked = sem.index.rank(sem.encode(q), k=100, types=t or None)
            v1, _ = evidence.finalize(es.lexical().db, [{'document_id': x['document_id']} for x in ranked], top_k=5,
                                      types=t or None)
            self.assertEqual(ids(r), [x['document_id'] for x in v1], q)
        for q, t, status, want in (('1:1', [], 'resolved', ['quran:1:1']), ('1:1', ['quran_text'], 'resolved', ['quran:1:1']),
                                   ('1:1', ['hadith_text'], 'type_mismatch', []), ('2:999', [], 'not_found', []),
                                   ('صحيح البخاري رقم 1', [], 'resolved', ['hadith:sunnah.com:bukhari:1']),
                                   ('صحيح البخاري رقم 1', ['fatwa'], 'type_mismatch', [])):
            r = search(self.engine, q, engine='semantic', material_types=t)
            self.assertEqual((ids(r), r['reference']['status'], r['engine']['semantic_invoked'],
                              r['engine']['engine_id']), (want, status, False, 'E_SEMANTIC_V2'), (q, t))

if __name__ == '__main__':
    unittest.main()
