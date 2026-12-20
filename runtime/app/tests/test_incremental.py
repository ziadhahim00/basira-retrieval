"""Incremental updates, releases, rollback, receipts and extensibility — on temporary test
knowledge bases only (see support.test_store)."""
import json
import os
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone

from support import synthetic_hadith_record as H, sha256, test_store, write_batch

from basira import contract, ingest
from basira import knowledge as K
from basira.engine import Engine
from basira.errors import ContractError, LockError, ReleaseError
from basira.releases import InjectedFault


def search(engine, query, types=(), top_k=20):
    return contract.call_tool(engine, 'search_knowledge', {'query': query, 'top_k': top_k,
                                                           'material_types': list(types)}, 'internal')


class Base(unittest.TestCase):
    def setUp(self):
        self.store = test_store()
        self.engine = Engine(self.store.root)
        self.dir = self.store.root.parent

    def db(self, release_id=None):
        return closing(K.connect_readonly(self.store.db_path(release_id or self.store.active_id())))

    def ingest(self, records, name='batch.jsonl', **kw):
        return ingest.run_batch_file(self.store, write_batch(self.dir / name, records), **kw)

    def doc(self, document_id=None, source_key=None):
        with self.db() as db:
            if document_id:
                return db.execute('SELECT * FROM documents WHERE document_id=?', (document_id,)).fetchone()
            return db.execute('SELECT * FROM documents WHERE source_key=?', (source_key,)).fetchone()

    def fts_rows(self):
        with self.db() as db:
            return {r[0]: (r[1], r[2], r[3]) for r in db.execute('SELECT rowid,document_id,title,text FROM search_index')}


class TestOperations(Base):
    def test_01_insert(self):
        before = self.store.active_id()
        out = self.ingest([H('A1')])
        self.assertEqual(out['summary']['operations']['INSERT'], 1)
        self.assertEqual(out['release']['parent_release_id'], before)
        row = self.doc(source_key='synthetic-test:A1')
        self.assertTrue(row['document_id'].startswith('hadith:uuid:'))       # no natural id given -> UUID, flagged
        self.assertEqual(row['identity_status'], 'needs_owner_decision')
        with self.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM identity_map WHERE document_id=?', (row['document_id'],)).fetchone()[0], 1)
            prov = db.execute('SELECT * FROM provenance WHERE document_id=?', (row['document_id'],)).fetchall()
        self.assertEqual(len(prov), 1)
        self.assertEqual(prov[0]['batch_id'], out['summary']['batch_id'])
        self.assertEqual(out['summary']['reindexed_ids'], [row['document_id']])
        hits = search(self.engine, 'نص اصطناعي للاختبار', ['hadith_text'])
        self.assertIn(row['document_id'], [r['document_id'] for r in hits['results']])

    def test_02_insert_with_natural_id(self):
        out = self.ingest([H('N1', natural_document_id='hadith:synthetic-test:N1')])
        self.assertEqual(out['summary']['operations']['INSERT'], 1)
        row = self.doc('hadith:synthetic-test:N1')
        self.assertEqual((row['identity_method'], row['identity_status']), ('natural_key', 'confirmed'))

    def test_03_update_keeps_identity(self):
        self.ingest([H('U1')], 'b1.jsonl')
        old = self.doc(source_key='synthetic-test:U1')
        n_before = self.count()
        out = self.ingest([H('U1', text='نص اصطناعي معدل للاختبار')], 'b2.jsonl')
        self.assertEqual(out['summary']['operations'], dict(INSERT=0, UPDATE=1, SKIP=0, DISABLE=0, REJECT=0, QUARANTINE=0))
        new = self.doc(source_key='synthetic-test:U1')
        self.assertEqual((new['document_id'], new['doc_rowid']), (old['document_id'], old['doc_rowid']))
        self.assertNotEqual(new['text_hash'], old['text_hash'])
        self.assertEqual(self.count(), n_before)                  # a text change never creates a new identity
        self.assertEqual(out['summary']['reindexed_ids'], [old['document_id']])
        # also addressable by its stable document_id
        out = self.ingest([{'document_id': old['document_id'], 'title': 'عنوان اختبار جديد'}], 'b3.jsonl')
        self.assertEqual(out['summary']['operations']['UPDATE'], 1)

    def count(self):
        with self.db() as db:
            return db.execute('SELECT count(*) FROM documents').fetchone()[0]

    def test_04_metadata_only_update_does_not_reindex(self):
        self.ingest([H('M1')], 'b1.jsonl')
        old = self.doc(source_key='synthetic-test:M1')
        fts_before = self.fts_rows()
        rec = H('M1')
        rec['metadata']['narrator'] = 'راوٍ اصطناعي'
        out = self.ingest([rec], 'b2.jsonl')
        self.assertEqual(out['summary']['reasons'], {'UPDATE:metadata_changed': 1})
        self.assertEqual(out['summary']['reindexed_ids'], [])
        new = self.doc(source_key='synthetic-test:M1')
        self.assertEqual(new['text_hash'], old['text_hash'])
        self.assertNotEqual(new['content_hash'], old['content_hash'])
        self.assertEqual(self.fts_rows(), fts_before)

    def test_05_reimport_unchanged_batch(self):
        recs = [H('R1'), H('R2'), H('R3', natural_document_id='hadith:synthetic-test:R3')]
        self.ingest(recs, 'same.jsonl')
        release = self.store.active_id()
        with self.db() as db:
            prov = db.execute('SELECT count(*) FROM provenance').fetchone()[0]
        n = self.count()
        out = self.ingest(recs, 'same.jsonl')
        self.assertEqual(out['summary']['operations']['SKIP'], 3)
        self.assertIsNone(out['release'])                      # nothing changed -> no new release
        self.assertEqual(self.store.active_id(), release)
        self.assertEqual(self.count(), n)
        with self.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM provenance').fetchone()[0], prov)

    def test_06_disable_explicit_only(self):
        self.ingest([H('D1'), H('D2')], 'b1.jsonl')
        d1 = self.doc(source_key='synthetic-test:D1')
        # a batch without D1/D2 leaves them untouched
        self.ingest([H('D3')], 'b2.jsonl')
        self.assertEqual(self.doc(d1['document_id'])['enabled'], 1)
        out = self.ingest([{'operation': 'disable', 'document_id': d1['document_id']}], 'b3.jsonl')
        self.assertEqual(out['summary']['operations']['DISABLE'], 1)
        row = self.doc(d1['document_id'])
        self.assertEqual(row['enabled'], 0)                     # kept, not deleted
        self.assertEqual(row['content_hash'], d1['content_hash'])
        self.assertEqual(self.doc(source_key='synthetic-test:D2')['enabled'], 1)
        hits = search(self.engine, 'نص اصطناعي للاختبار', ['hadith_text'])
        self.assertNotIn(d1['document_id'], [r['document_id'] for r in hits['results']])
        out = self.ingest([{'operation': 'disable', 'document_id': d1['document_id']}], 'b4.jsonl')
        self.assertEqual(out['summary']['reasons'], {'SKIP:already_disabled': 1})

    def test_07_reject_invalid(self):
        bad_meta = H('X2')
        del bad_meta['metadata']['grades']
        recs = ['{not json', dict(H('X1'), surprise=1), {'material_type': 'hadith_text', 'source_id': 'src.sunnah_com',
                                                         'source_key': 'synthetic-test:X3'},
                bad_meta, H('X4', material_type='unknown_type'), H('X5', source_id='src.unknown'),
                {'operation': 'delete', 'document_id': 'quran:1:1'}, {'document_id': 'hadith:does-not-exist'}]
        n, release = self.count(), self.store.active_id()
        out = self.ingest(recs)
        self.assertEqual(out['summary']['operations']['REJECT'], len(recs))
        self.assertIsNone(out['release'])
        self.assertEqual((self.count(), self.store.active_id()), (n, release))
        reasons = set(out['summary']['reasons'])
        for r in ('REJECT:invalid_json', 'REJECT:unknown_fields', 'REJECT:missing_fields', 'REJECT:validation_failed',
                  'REJECT:type_not_registered_or_not_operational', 'REJECT:unknown_operation', 'REJECT:unknown_document_id'):
            self.assertIn(r, reasons)
        self.assertTrue((self.store.batches / out['summary']['batch_id'] / 'rejected.jsonl').is_file())

    def test_08_source_key_conflicts_quarantined(self):
        with self.db() as db:
            key = db.execute("SELECT source_key FROM documents WHERE identity_method='uuid_fallback' "
                             "GROUP BY source_key HAVING count(*)>1 LIMIT 1").fetchone()[0]
        self.ingest([H('Q0')], 'b0.jsonl')
        q0 = self.doc(source_key='synthetic-test:Q0')
        recs = [dict(H('Q1'), source_key=key),                                         # ambiguous existing key
                {'document_id': q0['document_id'], 'source_key': 'synthetic-test:other'},  # id/key conflict
                H('Q2'), H('Q2', title='نسخة ثانية'),                                   # duplicate in batch
                H('Q3', natural_document_id='quran:1:1')]                               # natural id collision
        n = self.count()
        out = self.ingest(recs)
        self.assertEqual(out['summary']['operations']['QUARANTINE'], 5)
        self.assertEqual(out['summary']['reasons'], {'QUARANTINE:ambiguous_source_key': 1, 'QUARANTINE:source_key_conflict': 1,
                                                     'QUARANTINE:duplicate_in_batch': 2, 'QUARANTINE:natural_id_collision': 1})
        self.assertEqual(self.count(), n)
        lines = (self.store.batches / out['summary']['batch_id'] / 'quarantine.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 5)

    def test_09_provenance_and_legacy_preserved(self):
        with self.db() as db:
            legacy_before = {r[0]: r[1] for r in db.execute('SELECT document_id,legacy FROM documents')}
            prov_before = set(map(tuple, db.execute('SELECT * FROM provenance').fetchall()))
        self.ingest([H('P1', provenance={'input_id': 'synthetic-input-1', 'input_collection': 'synthetic.jsonl'})], 'b1.jsonl')
        self.ingest([H('P1', text='نص اصطناعي ثان', provenance={'input_id': 'synthetic-input-2',
                                                               'input_collection': 'synthetic.jsonl'})], 'b2.jsonl')
        did = self.doc(source_key='synthetic-test:P1')['document_id']
        with self.db() as db:
            inputs = sorted(r[0] for r in db.execute('SELECT input_id FROM provenance WHERE document_id=?', (did,)))
            prov_after = set(map(tuple, db.execute('SELECT * FROM provenance').fetchall()))
            legacy_after = {r[0]: r[1] for r in db.execute('SELECT document_id,legacy FROM documents')}
        self.assertEqual(inputs, ['synthetic-input-1', 'synthetic-input-2'])
        self.assertTrue(prov_before <= prov_after)
        self.assertEqual({k: legacy_after[k] for k in legacy_before}, legacy_before)

    def test_10_only_changed_items_reindexed(self):
        self.ingest([H('I1'), H('I2'), H('I3')], 'b1.jsonl')
        ids = {k: self.doc(source_key=f'synthetic-test:{k}')['document_id'] for k in ('I1', 'I2', 'I3')}
        before = self.fts_rows()
        meta_change = H('I2')
        meta_change['metadata']['narrator'] = 'راوٍ'
        out = self.ingest([H('I1', text='نص اصطناعي جديد للفهرسة'), meta_change, H('I3')], 'b2.jsonl')
        self.assertEqual(out['summary']['operations']['UPDATE'], 2)
        self.assertEqual(out['summary']['operations']['SKIP'], 1)
        self.assertEqual(out['summary']['reindexed_ids'], [ids['I1']])
        after = self.fts_rows()
        changed = {rowid for rowid in before if before[rowid] != after.get(rowid)}
        self.assertEqual({before[r][0] for r in changed}, {ids['I1']})
        self.assertEqual(len(after), len(before))


class TestReleases(Base):
    def assert_untouched(self, release, sha, n_releases):
        self.assertEqual(self.store.active_id(), release)
        self.assertEqual(sha256(self.store.db_path(release)), sha)
        self.assertEqual(len(self.store.list()), n_releases)
        self.assertEqual(list(self.store.staging.iterdir()) if self.store.staging.exists() else [], [])

    def test_11_transaction_failure(self):
        release, sha, n = self.store.active_id(), sha256(self.store.db_path(self.store.active_id())), len(self.store.list())
        for fault in ('copy', 'apply', 'validate'):
            with self.assertRaises((InjectedFault, ReleaseError)):
                self.ingest([H('F1')], fault=fault)
            self.assert_untouched(release, sha, n)
        events = [e['event'] for e in self.store.history()]
        self.assertEqual(events.count('release_failed'), 3)
        self.assertIsNone(self.doc(source_key='synthetic-test:F1'))

    def test_12_activation_failure(self):
        release = self.store.active_id()
        with self.assertRaises(InjectedFault):
            self.ingest([H('F2')], fault='activate')
        self.assertEqual(self.store.active_id(), release)            # still the old release
        self.assertIsNone(self.doc(source_key='synthetic-test:F2'))
        built = [r for r in self.store.list() if not r['active']]
        self.assertEqual(len(built), 1)                               # validated but never activated
        self.store.activate(built[0]['release_id'])                   # can be activated later explicitly
        self.assertIsNotNone(self.doc(source_key='synthetic-test:F2'))

    def test_13_rollback(self):
        first = self.store.active_id()
        self.ingest([H('RB1')])
        second = self.store.active_id()
        did = self.doc(source_key='synthetic-test:RB1')['document_id']
        self.assertEqual(self.store.rollback(), first)
        self.assertEqual(self.store.active_id(), first)
        self.assertIsNone(self.doc(did))
        self.assertTrue(self.store.db_path(second).is_file())           # kept for roll-forward
        self.store.activate(second)
        self.assertIsNotNone(self.doc(did))
        self.assertEqual([e['event'] for e in self.store.history()][-2:], ['rolled_back', 'activated'])

    def test_14_receipt_rejected_after_release_change(self):
        r = search(self.engine, 'الرحمن الرحيم', top_k=3)
        ids = [x['document_id'] for x in r['results']]
        ok = self.engine.validate(r['retrieval_id'], ids, 'internal')
        self.assertTrue(ok['allowed'])
        self.ingest([H('RC1')])
        v = self.engine.validate(r['retrieval_id'], ids, 'internal')
        self.assertEqual((v['allowed'], v['reason']), (False, 'release_changed'))
        r2 = search(self.engine, 'الرحمن الرحيم', top_k=3)
        self.store.rollback()
        v = self.engine.validate(r2['retrieval_id'], [x['document_id'] for x in r2['results']], 'internal')
        self.assertEqual(v['reason'], 'release_changed')

    def test_15_single_writer_lock(self):
        with self.store.lock('test'):
            with self.assertRaises(LockError):
                self.ingest([H('L1')])
            with self.assertRaises(LockError):
                self.store.rollback()
        self.assertFalse(self.store.lock_file.exists())

    def test_16_pinned_release_during_retrieval(self):
        """The engine reads ACTIVE once per call: a release switch between calls is seen by the next
        call only, and a receipt is bound to the release it was produced from."""
        r1 = search(self.engine, 'الحمد لله', top_k=2)
        self.ingest([H('PIN1')])
        r2 = search(self.engine, 'الحمد لله', top_k=2)
        self.assertNotEqual(r1['release_id'], r2['release_id'])
        self.assertEqual(r2['release_id'], self.store.active_id())


class TestRuntimeSeparation(Base):
    def test_17_retrieval_never_writes_knowledge_db(self):
        path = self.store.db_path(self.store.active_id())
        before, files = sha256(path), sorted(os.listdir(path.parent))
        mtime = path.stat().st_mtime_ns
        for q in ('الرحمن', '1:1', 'الصلاة', 'zzzz', 'من'):
            r = search(self.engine, q, top_k=5)
            self.engine.validate(r['retrieval_id'], [x['document_id'] for x in r['results']] or ['x'], 'internal')
        self.engine.inspect()
        self.assertEqual(sha256(path), before)
        self.assertEqual(path.stat().st_mtime_ns, mtime)
        self.assertEqual(sorted(os.listdir(path.parent)), files)        # no -wal / -shm / -journal
        with self.assertRaises(sqlite3.OperationalError):
            with self.db() as db:
                db.execute("UPDATE documents SET enabled=0")

    def test_18_receipts_in_runtime_db_without_query_text(self):
        q = 'استعلام سري للاختبار'
        r = search(self.engine, q)
        raw = self.store.runtime_db.read_bytes()
        for suffix in ('-wal',):
            p = self.store.runtime_db.with_name(self.store.runtime_db.name + suffix)
            if p.exists():
                raw += p.read_bytes()
        self.assertNotIn(q.encode('utf-8'), raw)
        rec = self.engine.runtime.get(r['retrieval_id'])
        self.assertEqual(rec['release_id'], self.store.active_id())
        self.assertEqual(set(rec), {'retrieval_id', 'release_id', 'profile', 'created_at', 'expires_at', 'citations'})
        with self.db() as db:
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='receipts'").fetchone())

    def test_19_receipt_expiry_and_purge(self):
        past = datetime.now(timezone.utc) - timedelta(minutes=11)
        rid, _ = self.engine.runtime.issue(self.store.active_id(), 'internal', [], clock=past)
        v = self.engine.validate(rid, ['quran:1:1'], 'internal')
        self.assertEqual(v['reason'], 'invalid_or_expired_receipt')
        search(self.engine, 'الرحمن')                                     # purges expired receipts
        self.assertIsNone(self.engine.runtime.get(rid))
        r = search(self.engine, 'الرحمن', top_k=1)
        v = self.engine.validate(r['retrieval_id'], [r['results'][0]['document_id']], 'claude')
        self.assertEqual(v['reason'], 'invalid_or_expired_receipt')     # profile mismatch


class TestExtensibility(Base):
    TYPE = {'type_id': 'synthetic_report', 'version': '1', 'description': 'Synthetic test type (tests only).',
            'operational': True, 'id_prefix': 'synthreport', 'allow_additional': True,
            'fields': [{'name': 'organization', 'types': ['str']}, {'name': 'year', 'types': ['int'], 'nullable': True},
                       {'name': 'topics', 'types': ['list']}]}
    SOURCE = {'source_id': 'src.synthetic_test', 'name': 'Synthetic test source', 'url': None,
              'material_types': ['synthetic_report'], 'notes': 'tests only'}

    def record(self, key, **meta):
        return {'material_type': 'synthetic_report', 'title': 'تقرير اصطناعي ' + key,
                'text': 'تقرير اصطناعي عن الطاقة الشمسية في المدارس ' + key, 'source_id': 'src.synthetic_test',
                'source_key': key, 'reference': 'SYN-' + key, 'original_url': None, 'language': 'ar',
                'metadata': dict({'organization': 'منظمة اختبار', 'year': 2026, 'topics': ['اختبار']}, **meta)}

    def test_20_new_type_without_engine_change(self):
        with self.assertRaises(ContractError):
            search(self.engine, 'الطاقة الشمسية', ['synthetic_report'])
        out = self.ingest([self.record('S1')])
        self.assertEqual(out['summary']['reasons'], {'REJECT:type_not_registered_or_not_operational': 1})
        ingest.register_source(self.store, self.SOURCE)
        ingest.register_type(self.store, self.TYPE)
        self.assertIn('synthetic_report', self.engine.material_types())
        out = self.ingest([self.record('S1'), self.record('S2', year='bad')])
        self.assertEqual(out['summary']['operations']['INSERT'], 1)
        self.assertEqual(out['summary']['operations']['REJECT'], 1)     # registry type check (year must be int)
        r = search(self.engine, 'الطاقة الشمسية', ['synthetic_report'])
        self.assertEqual([x['material_type'] for x in r['results']], ['synthetic_report'])
        self.assertTrue(r['results'][0]['document_id'].startswith('synthreport:uuid:'))
        self.assertEqual(r['results'][0]['review_status'], 'not_reviewed')
        self.assertIn('synthetic_report', json.dumps(contract.tools(self.engine.material_types())))
        v = self.engine.validate(r['retrieval_id'], [r['results'][0]['document_id']], 'internal')
        self.assertTrue(v['allowed'])

    def test_21_future_type_spec(self):
        from basira.typespecs import future_type_json
        ingest.register_type(self.store, future_type_json('research_paper'))
        self.assertIn('research_paper', self.engine.material_types())
        with self.assertRaises(ContractError):
            ingest.register_type(self.store, dict(self.TYPE, type_id='hadith_text'))


if __name__ == '__main__':
    unittest.main()
