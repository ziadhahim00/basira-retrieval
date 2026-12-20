"""Sprint 2 closeout regressions: concurrent grade commands, re-import identity, restore from the
canonical export + change journal. Temporary test releases and synthetic records only."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from support import ROOT, synthetic_hadith_record as H, test_canonical, test_store, write_batch

from basira import grades, ingest
from basira import knowledge as K
from basira.errors import ReleaseError
from basira.journal import restore
from basira.releases import InjectedFault, ReleaseStore
from basira_canonical.grading import make_grade

DOC = 'hadith:synthetic-test:C1'


def snapshot(store):
    """Everything restorable, keyed for comparison (release-specific columns excluded)."""
    with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
        return {'documents': {r['document_id']: (K.row_to_document(r), r['doc_rowid']) for r in db.execute('SELECT * FROM documents')},
                'provenance': sorted(map(tuple, db.execute('SELECT * FROM provenance'))),
                'identity_map': sorted(map(tuple, db.execute('SELECT * FROM identity_map'))),
                'grades': sorted(map(tuple, db.execute('SELECT * FROM hadith_grades'))),
                'types': sorted(map(tuple, db.execute('SELECT * FROM types'))),
                'sources': sorted(map(tuple, db.execute('SELECT * FROM sources'))),
                'search': sorted(map(tuple, db.execute('SELECT rowid,document_id,title,text FROM search_index')))}


class Base(unittest.TestCase):
    def setUp(self):
        self.store = test_store()
        self.n = 0

    def ingest(self, records, **kw):
        self.n += 1
        return ingest.run_batch_file(self.store, write_batch(self.store.root.parent / f'b{self.n}.jsonl', records), **kw)

    def ids(self):
        with closing(K.connect_readonly(self.store.db_path(self.store.active_id()))) as db:
            return {r[0]: r[1] for r in db.execute("SELECT source_key, document_id FROM documents WHERE source_key LIKE 'synthetic-test:%'")}

    def identity_rows(self):
        with closing(K.connect_readonly(self.store.db_path(self.store.active_id()))) as db:
            return db.execute('SELECT count(*) FROM identity_map').fetchone()[0]


class TestConcurrentGrades(Base):
    def setUp(self):
        super().setUp()
        rec = H('C1', natural_document_id=DOC)
        rec['metadata']['grades'] = [make_grade(grade_id=DOC + '#grade:imported:grade_en', original_grade='SYNTHETIC-IMPORTED',
                                                original_field='grade_en', source='src.sunnah_com', entry_method='imported')]
        self.ingest([rec])

    def run_concurrently(self, *calls):
        """Start every call while the update lock is held, so all of them are waiting at once; with the
        Sprint 2 code they had already read the hadith before waiting (lost update)."""
        out, errors = [], []

        def worker(fn):
            try:
                out.append(fn())
            except Exception as exc:          # recorded and asserted below
                errors.append(exc)
        with self.store.lock('test-hold'):
            threads = [threading.Thread(target=worker, args=(fn,)) for fn in calls]
            for t in threads:
                t.start()
            time.sleep(0.5)
        for t in threads:
            t.join(120)
        self.assertEqual(errors, [])
        return out

    def add(self, text):
        return lambda: grades.add(self.store, DOC, grade=text, scholar='Synthetic Scholar', source='Synthetic Book',
                                  reference='p. 0', recorded_by='closeout-test')

    def test_two_concurrent_adds_keep_both(self):
        before = len(self.store.list())
        out = self.run_concurrently(self.add('SYNTHETIC-A'), self.add('SYNTHETIC-B'))
        got = {g['grade_id']: g['original_grade'] for g in grades.show(self.store, DOC)['grades']}
        for r in out:
            self.assertIn(r['grade_id'], got)
        self.assertEqual(sorted(got.values()), ['SYNTHETIC-A', 'SYNTHETIC-B', 'SYNTHETIC-IMPORTED'])
        self.assertEqual(len(self.store.list()), before + 2)       # serialised: two releases, one after the other

    def test_concurrent_add_and_edit(self):
        gid = self.add('SYNTHETIC-A')()['grade_id']
        edit = lambda: grades.edit(self.store, gid, recorded_by='closeout-test', reference='p. 9')
        out = self.run_concurrently(self.add('SYNTHETIC-B'), edit)
        g = {x['grade_id']: x for x in grades.show(self.store, DOC)['grades']}
        self.assertEqual(g[gid]['status'], 'superseded')
        self.assertEqual({x['original_grade'] for x in g.values() if x['status'] == 'active'},
                         {'SYNTHETIC-IMPORTED', 'SYNTHETIC-A', 'SYNTHETIC-B'})
        self.assertEqual(len(out), 2)

    def test_conflicting_concurrent_edits_second_is_refused(self):
        gid = self.add('SYNTHETIC-A')()['grade_id']
        e1 = lambda: grades.edit(self.store, gid, recorded_by='t', reference='p. 1')
        e2 = lambda: grades.edit(self.store, gid, recorded_by='t', reference='p. 2')
        # the second edit is derived under the lock from the state left by the first: it is refused,
        # instead of silently superseding the wrong entry
        e1()
        with self.assertRaises(Exception) as cm:
            e2()
        self.assertIn('Only active manual grades can change', str(cm.exception))
        actives = [x for x in grades.show(self.store, DOC)['grades'] if x['status'] == 'active' and x['entry_method'] == 'manual']
        self.assertEqual([x['reference'] for x in actives], ['p. 1'])


class TestReimportIdentity(Base):
    def test_reimport_never_creates_new_uuid(self):
        batch = [H('U1'), H('U2'), H('U3')]
        self.ingest(batch)
        ids, n_ident = self.ids(), self.identity_rows()
        self.assertTrue(all(v.startswith('hadith:uuid:') for v in ids.values()))
        for _ in range(2):
            out = self.ingest(batch)
            self.assertEqual(out['summary']['operations']['SKIP'], 3)
            self.assertEqual((self.ids(), self.identity_rows()), (ids, n_ident))
        out = self.ingest([H('U1', text='نص اصطناعي معدل U1'), H('U2'), H('U3')])
        self.assertEqual(out['summary']['reasons'], {'UPDATE:content_changed': 1, 'SKIP:unchanged': 2})
        self.assertEqual((self.ids(), self.identity_rows()), (ids, n_ident))

    def test_unprovable_identity_is_quarantined(self):
        self.ingest([H('U1')])
        ids, n_ident = self.ids(), self.identity_rows()
        no_key = {k: v for k, v in H('U9').items() if k != 'source_key'}
        recs = [no_key,                                              # no identity key at all
                H('U5', text='نص اصطناعي للاختبار فقط U1'),            # new key, text of an existing document
                H('U6', text='نص مكرر اصطناعي'), H('U7', text='نص مكرر اصطناعي')]   # one new text under two new keys
        out = self.ingest(recs)
        self.assertEqual(out['summary']['reasons'], {'QUARANTINE:identity_not_provable': 1,
                                                     'QUARANTINE:text_matches_existing_document': 1,
                                                     'QUARANTINE:duplicate_in_batch': 2})
        self.assertIsNone(out['release'])
        self.assertEqual((self.ids(), self.identity_rows()), (ids, n_ident))
        lines = (self.store.batches / out['summary']['batch_id'] / 'quarantine.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 4)


class TestRestore(Base):
    def build_history(self):
        self.ingest([H('R1'), H('R2', natural_document_id='hadith:synthetic-test:R2'), H('R3')])
        meta = H('R3')
        meta['metadata']['narrator'] = 'راوٍ اصطناعي'
        self.ingest([H('R1', text='نص اصطناعي معدل R1'), meta])
        self.ingest([{'operation': 'disable', 'source_id': 'src.sunnah_com', 'source_key': 'synthetic-test:R3'}])
        g1 = grades.add(self.store, 'hadith:synthetic-test:R2', grade='SYNTHETIC-1', scholar='S', source='B',
                        reference='p. 1', recorded_by='t')['grade_id']
        g2 = grades.edit(self.store, g1, recorded_by='t', reference='p. 2')['grade_id']
        grades.add(self.store, 'hadith:synthetic-test:R2', grade='SYNTHETIC-2', scholar='S2', source='B2',
                   reference='p. 3', recorded_by='t')
        grades.remove(self.store, g2, recorded_by='t')
        ingest.register_source(self.store, {'source_id': 'src.synthetic_test', 'name': 'Synthetic test source'})
        ingest.register_type(self.store, {'type_id': 'synthetic_report', 'version': '1', 'description': 'tests only',
                                          'fields': [{'name': 'organization', 'types': ['str']}]})
        self.ingest([{'material_type': 'synthetic_report', 'title': 'تقرير', 'text': 'تقرير اصطناعي', 'source_id': 'src.synthetic_test',
                      'source_key': 'S1', 'reference': 'S1', 'language': 'ar', 'metadata': {'organization': 'x'}}])
        self.ingest([H('R9')])                   # this release is rolled back: not part of the restored chain
        self.store.rollback()
        self.ingest([H('R10')])

    def test_restore_reproduces_active_release(self):
        self.build_history()
        original = snapshot(self.store)
        target = tempfile.mkdtemp(prefix='basira-restore-')
        report = restore(test_canonical(), self.store.root / 'journal', Path(target) / 'data', self.store.active_id())
        self.assertTrue(report['verified'])
        restored = snapshot(ReleaseStore(Path(target) / 'data'))
        for key in original:
            self.assertEqual(restored[key], original[key], key)
        self.assertNotIn('synthetic-test:R9', json.dumps(restored['documents'], ensure_ascii=False))
        manual = [g for g in restored['grades'] if g[3] == 'manual']
        self.assertEqual(sorted(g[4] for g in manual), ['active', 'removed', 'superseded'])

    def test_restore_cli_and_failures(self):
        self.ingest([H('R1')])
        target = Path(tempfile.mkdtemp(prefix='basira-restore-')) / 'data'
        p = subprocess.run([sys.executable, '-I', str(ROOT / 'launch.py'), '--data', str(target), 'restore',
                            '--canonical', str(test_canonical()), '--journal', str(self.store.root / 'journal')],
                           capture_output=True, text=True, encoding='utf-8', timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(json.loads(p.stdout)['verified'])
        with self.assertRaises(ReleaseError):            # target not empty
            restore(test_canonical(), self.store.root / 'journal', target, self.store.active_id())
        with self.assertRaises(ReleaseError):            # incomplete journal
            restore(test_canonical(), self.store.root / 'journal', Path(tempfile.mkdtemp()) / 'd', 'rel-missing')

    def test_failed_release_leaves_no_journal_entry(self):
        before = sorted(p.name for p in (self.store.root / 'journal').iterdir())
        with self.assertRaises(InjectedFault):
            self.ingest([H('F1')], fault='apply')
        self.assertEqual(sorted(p.name for p in (self.store.root / 'journal').iterdir()), before)


if __name__ == '__main__':
    unittest.main()
