"""Manual hadith grade administration — synthetic hadith records in temporary test releases only.
No real grade is added to any real hadith."""
import json
import subprocess
import sys
import unittest

from support import ROOT, synthetic_hadith_record as H, test_store, write_batch

from basira import contract, grades, ingest
from basira.engine import Engine
from basira.errors import ContractError
from basira_canonical.grading import make_grade

DOC = 'hadith:synthetic-test:G1'
IMPORTED = make_grade(grade_id=DOC + '#grade:imported:grade_en', original_grade='SYNTHETIC-IMPORTED-GRADE',
                      original_field='grade_en', scholar='Synthetic Scholar A', source='src.sunnah_com',
                      entry_method='imported')


def graded_record(**over):
    rec = H('G1', natural_document_id=DOC)
    rec['metadata']['grades'] = [dict(IMPORTED)]
    rec.update(over)
    return rec


class TestGrades(unittest.TestCase):
    def setUp(self):
        self.store = test_store()
        self.engine = Engine(self.store.root)
        ingest.run_batch_file(self.store, write_batch(self.store.root.parent / 'g.jsonl', [graded_record()]))
        self.before = grades.show(self.store, DOC)

    def add(self, **kw):
        args = dict(grade='SYNTHETIC-MANUAL-GRADE', scholar='Synthetic Scholar B', source='Synthetic Book',
                    reference='vol. 0, p. 0', recorded_by='test-suite')
        args.update(kw)
        return grades.add(self.store, DOC, **args)

    def retrieved(self):
        r = contract.call_tool(self.engine, 'search_knowledge', {'query': 'نص اصطناعي للاختبار', 'top_k': 20,
                                                                 'material_types': ['hadith_text']}, 'internal')
        return next(x for x in r['results'] if x['document_id'] == DOC)

    def test_find_and_show(self):
        self.assertEqual(grades.search(self.engine, DOC)[0]['document_id'], DOC)
        self.assertEqual(grades.search(self.engine, 'SYNTHETIC G1')[0]['document_id'], DOC)       # by reference
        self.assertIn(DOC, [x['document_id'] for x in grades.search(self.engine, 'نص اصطناعي للاختبار')])
        self.assertEqual(self.before['grades'], [IMPORTED])
        ingest.run_batch_file(self.store, write_batch(self.store.root.parent / 'g2.jsonl', [H('G0')]))
        no_grade = grades.search(self.engine, 'SYNTHETIC G0')[0]
        self.assertEqual((no_grade['grades'], no_grade['grade_status']), ([], 'no_grade_recorded'))

    def test_add_keeps_text_and_identity(self):
        release = self.store.active_id()
        old = self.engine_row()
        out = self.add()
        self.assertNotEqual(self.store.active_id(), release)                 # went through a new release
        new = self.engine_row()
        self.assertEqual((new['document_id'], new['text'], new['text_hash'], new['doc_rowid']),
                         (old['document_id'], old['text'], old['text_hash'], old['doc_rowid']))
        self.assertNotEqual(new['content_hash'], old['content_hash'])
        g = grades.show(self.store, DOC)['grades']
        self.assertEqual(g[0], IMPORTED)                                     # imported grade untouched
        manual = g[1]
        self.assertEqual(manual['grade_id'], out['grade_id'])
        self.assertTrue(manual['grade_id'].startswith('grade:manual:'))
        self.assertEqual((manual['entry_method'], manual['status'], manual['original_grade'], manual['scholar'],
                          manual['source'], manual['reference'], manual['recorded_by']),
                         ('manual', 'active', 'SYNTHETIC-MANUAL-GRADE', 'Synthetic Scholar B', 'Synthetic Book',
                          'vol. 0, p. 0', 'test-suite'))
        self.assertTrue(manual['recorded_at'])
        item = self.retrieved()                                              # multiple grades, both sources shown
        self.assertEqual([x['entry_method'] for x in item['grades']], ['imported', 'manual'])
        self.assertEqual(out['summary']['reindexed_ids'], [])                # metadata only

    def engine_row(self):
        from contextlib import closing
        from basira import knowledge as K
        with closing(K.connect_readonly(self.store.db_path(self.store.active_id()))) as db:
            return db.execute('SELECT * FROM documents WHERE document_id=?', (DOC,)).fetchone()

    def test_add_rejections(self):
        for bad in ({'grade': 'حكم :'}, {'grade': 'حكم:'}, {'grade': ' '}, {'scholar': ''}, {'source': None},
                    {'reference': ''}, {'recorded_by': ''}):
            with self.assertRaises(ContractError, msg=bad):
                self.add(**bad)
        with self.assertRaises(ContractError):
            grades.add(self.store, 'quran:1:1', grade='x', scholar='x', source='x', reference='x', recorded_by='x')
        with self.assertRaises(ContractError):
            grades.add(self.store, 'hadith:missing', grade='x', scholar='x', source='x', reference='x', recorded_by='x')
        self.assertEqual(grades.show(self.store, DOC)['grades'], [IMPORTED])

    def test_edit_and_remove(self):
        gid = self.add()['grade_id']
        new_id = grades.edit(self.store, gid, recorded_by='test-suite', reference='vol. 0, p. 1')['grade_id']
        all_g = {g['grade_id']: g for g in grades.show(self.store, DOC)['grades']}
        self.assertEqual(all_g[gid]['status'], 'superseded')
        self.assertEqual((all_g[new_id]['supersedes'], all_g[new_id]['reference']), (gid, 'vol. 0, p. 1'))
        self.assertEqual([g['grade_id'] for g in self.retrieved()['grades']], [IMPORTED['grade_id'], new_id])
        with self.assertRaises(ContractError):                               # imported grades are immutable
            grades.edit(self.store, IMPORTED['grade_id'], recorded_by='t', grade='x')
        with self.assertRaises(ContractError):
            grades.remove(self.store, IMPORTED['grade_id'], recorded_by='t')
        with self.assertRaises(ContractError):                               # superseded entries are frozen
            grades.edit(self.store, gid, recorded_by='t', grade='x')
        grades.remove(self.store, new_id, recorded_by='test-suite')
        self.assertEqual(self.retrieved()['grades'], [IMPORTED])
        statuses = [g['status'] for g in grades.show(self.store, DOC)['grades']]
        self.assertEqual(statuses, ['active', 'superseded', 'removed'])     # kept for audit

    def test_source_update_keeps_manual_grades(self):
        gid = self.add()['grade_id']
        out = ingest.run_batch_file(self.store, write_batch(self.store.root.parent / 'g3.jsonl',
                                                            [graded_record(title='عنوان اصطناعي محدث')]))
        self.assertEqual(out['summary']['operations']['UPDATE'], 1)
        self.assertIn(gid, [g['grade_id'] for g in grades.show(self.store, DOC)['grades']])

    def test_failed_grade_release_keeps_active(self):
        release = self.store.active_id()
        with self.assertRaises(Exception):
            self.add(fault='validate')
        self.assertEqual(self.store.active_id(), release)
        self.assertEqual(grades.show(self.store, DOC)['grades'], [IMPORTED])

    def test_public_interfaces_cannot_edit(self):
        self.assertEqual([t['name'] for t in contract.tools()], ['search_knowledge', 'validate_evidence'])
        self.assertTrue(all(t['annotations']['readOnlyHint'] for t in contract.tools()))
        self.assertFalse([e for e in contract.ENDPOINTS if e['method'] == 'POST' and 'grade' in e['path']])
        with self.assertRaises(ContractError):
            contract.call_tool(self.engine, 'add_grade', {}, 'claude')

    def test_cli(self):
        base = [sys.executable, '-I', str(ROOT / 'launch.py'), '--data', str(self.store.root), 'grades']
        run = lambda *a: subprocess.run(base + list(a), capture_output=True, text=True, encoding='utf-8')
        p = run('add', DOC, '--grade', 'SYNTHETIC-CLI-GRADE', '--scholar', 'Synthetic Scholar C', '--source',
                'Synthetic Book', '--reference', 'p. 2', '--by', 'test-suite')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        gid = json.loads(p.stdout)['grade_id']
        p = run('show', DOC)
        self.assertIn(gid, p.stdout)
        p = run('add', DOC, '--grade', 'حكم :', '--scholar', 's', '--source', 's', '--reference', 'r', '--by', 't')
        self.assertEqual(p.returncode, 2)
        self.assertIn('not a grade', json.loads(p.stdout)['detail'])
        p = run('remove', gid, '--by', 'test-suite')
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == '__main__':
    unittest.main()
