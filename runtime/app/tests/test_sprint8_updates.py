"""Sprint 8: future updates with SYNTHETIC records only (temporary test store + its own small index, real model).

Covers: insert / update / disable through the existing ingestion pipeline; the semantic index is refused for the new
content (never used stale) until `index update`; the update re-encodes only what changed; disabled documents are
never returned by any engine; metadata-only changes keep the index valid; rollback re-selects the matching index;
a new material type works in all three engines without engine changes.
"""
import hashlib
import json
import unittest

import sprint8_support as S8
from support import synthetic_hadith_record as H, write_batch

from basira import contract, ingest
from basira import knowledge as K
from basira.engine import Engine
from basira.engines import EngineUnavailable
from basira.index_admin import run_index_command

TEXT_NEW = 'حديث اصطناعي للاختبار عن سقاية الطيور في أيام الحر الشديد'
TEXT_OLD = 'حديث اصطناعي للاختبار عن غرس النخيل في الأرض البور'
TEXT_UPD = 'حديث اصطناعي للاختبار عن إطعام القطط الضالة في الشتاء'
TEXT_DIS = 'حديث اصطناعي للاختبار عن تنظيف الطريق من الحجارة'


def search(eng, query, mode, top_k=10, types=()):
    return contract.call_tool(eng, 'search_knowledge', {'query': query, 'top_k': top_k, 'engine': mode,
                                                        'material_types': list(types)}, 'internal')


def ids(r):
    return [x['document_id'] for x in r['results']]


class TestSyntheticUpdates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        S8.require_semantic()
        cls.store = S8.semantic_test_store()
        cls.dir = cls.store.root.parent
        # release R1: two synthetic hadith that will later be updated / disabled
        ingest.run_batch_file(cls.store, write_batch(cls.dir / 'r1.jsonl', [H('U1', TEXT_OLD), H('D1', TEXT_DIS)]))
        cls.eng = Engine(cls.store.root)
        rep = run_index_command(cls.eng, S8.index_args('update'))
        assert rep['status'] == 'complete', rep
        cls.r1 = cls.store.active_id()

    def doc_id(self, key):
        with K.connect_readonly(self.store.db_path(self.store.active_id())) as db:
            return db.execute('SELECT document_id FROM documents WHERE source_key=?', ('synthetic-test:' + key,)
                              ).fetchone()[0]

    def test_1_full_cycle(self):
        eng = self.eng
        u1, d1 = self.doc_id('U1'), self.doc_id('D1')
        for mode in ('lexical', 'semantic', 'hybrid'):
            self.assertIn(d1, ids(search(eng, TEXT_DIS, mode)), mode)
        fp_r1 = eng.engines.fingerprint()

        # --- release R2: insert + text update + disable
        out = ingest.run_batch_file(self.store, write_batch(self.dir / 'r2.jsonl', [
            H('N1', TEXT_NEW), dict(H('U1', TEXT_UPD), document_id=u1),
            {'operation': 'disable', 'document_id': d1}]))
        self.assertEqual({k: v for k, v in out['summary']['operations'].items() if v},
                         {'INSERT': 1, 'UPDATE': 1, 'DISABLE': 1})
        n1 = self.doc_id('N1')

        # the old index is refused for the new content, in every semantic interface; lexical keeps working
        for mode in ('semantic', 'hybrid'):
            with self.assertRaises(EngineUnavailable) as cm:
                search(eng, TEXT_NEW, mode)
            self.assertEqual((cm.exception.mode, cm.exception.reason), (mode, 'semantic_index_incompatible'))
        st = eng.engine_status()['engines']
        self.assertEqual((st['semantic']['available'], st['semantic']['reason']), (False, 'semantic_index_incompatible'))
        r = search(eng, TEXT_NEW, 'lexical')
        self.assertIn(n1, ids(r))
        self.assertNotIn(d1, ids(search(eng, TEXT_DIS, 'lexical')))
        self.assertNotEqual(eng.engines.fingerprint(), fp_r1)

        # incremental index update: only the inserted and the changed document are encoded
        rep = run_index_command(eng, S8.index_args('update'))
        self.assertEqual(rep['status'], 'complete', rep)
        self.assertEqual((rep['documents_inserted'], rep['documents_rechunked_changed'],
                          rep['documents_disabled_dropped']), (1, 1, 1))
        self.assertGreater(rep['documents_reused_unchanged'], 500)
        self.assertLessEqual(rep['vectors_encoded'], 4)
        val = run_index_command(eng, S8.index_args('validate'))
        self.assertTrue(val['ok'], val['failures'])

        for mode in ('lexical', 'semantic', 'hybrid'):
            r = search(eng, TEXT_NEW, mode)
            self.assertEqual(r['engine']['used'], mode)
            self.assertIn(n1, ids(r), mode)
            r = search(eng, TEXT_UPD, mode)
            hit = [x for x in r['results'] if x['document_id'] == u1]
            self.assertTrue(hit, mode)
            self.assertEqual(hit[0]['text'], TEXT_UPD)                    # new text, never the old one
            self.assertEqual(hit[0]['text_hash'], hashlib.sha256(TEXT_UPD.encode()).hexdigest())
            for q in (TEXT_DIS, TEXT_OLD):
                self.assertNotIn(d1, ids(search(eng, q, mode, top_k=20)), mode)    # disabled: never returned
            v = eng.validate(r['retrieval_id'], [u1], 'internal')
            self.assertTrue(v['allowed'])

        # --- rollback to R1: the R1 index is selected again automatically (it was never modified)
        self.store.rollback(self.r1)
        r = search(eng, TEXT_DIS, 'semantic')
        self.assertEqual(r['release_id'], self.r1)
        self.assertIn(d1, ids(r))
        self.assertEqual(r['engine']['knowledge_fingerprint'], fp_r1)
        self.store.activate(out['release']['release_id'])

    def test_2_metadata_only_update_keeps_index(self):
        eng = self.eng
        before = eng.engine_status()['engines']['semantic']
        if not before['available']:
            run_index_command(eng, S8.index_args('update'))
        fp = None
        r = search(eng, 'الصلاة', 'semantic')
        fp = r['engine']['knowledge_fingerprint']
        u1 = self.doc_id('U1')
        rec = dict(H('U1', None), document_id=u1)
        rec.pop('text')
        rec['metadata'] = dict(rec['metadata'], narrator='راوٍ اصطناعي')
        out = ingest.run_batch_file(self.store, write_batch(self.dir / 'meta.jsonl', [rec]))
        self.assertEqual(out['summary']['operations'].get('UPDATE'), 1)
        r = search(eng, 'الصلاة', 'semantic')
        self.assertEqual(r['engine']['knowledge_fingerprint'], fp)       # metadata is not part of the fingerprint
        self.assertEqual(r['release_id'], self.store.active_id())

    def test_3_new_material_type_in_all_engines(self):
        from test_incremental import TestExtensibility as X
        eng = self.eng
        ingest.register_source(self.store, X.SOURCE)
        ingest.register_type(self.store, X.TYPE)
        rec = X.record(X, 'S8')
        ingest.run_batch_file(self.store, write_batch(self.dir / 'type.jsonl', [rec]))
        with self.assertRaises(EngineUnavailable):
            search(eng, 'الطاقة الشمسية في المدارس', 'semantic', types=['synthetic_report'])
        rep = run_index_command(eng, S8.index_args('update'))
        self.assertIn(rep['status'], ('complete', 'no_change'), rep)
        for mode in ('lexical', 'semantic', 'hybrid'):
            r = search(eng, 'الطاقة الشمسية في المدارس', mode, types=['synthetic_report'])
            self.assertEqual([x['material_type'] for x in r['results']], ['synthetic_report'], mode)
            self.assertTrue(r['results'][0]['document_id'].startswith('synthreport:uuid:'))
        self.assertIn('synthetic_report', json.dumps(contract.tools(eng.material_types())))


if __name__ == '__main__':
    unittest.main()
