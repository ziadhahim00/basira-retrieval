"""Sprint 8: the three REAL engines on the REAL release through HTTP, MCP (stdio subprocess) and CLI (subprocess).
Read-only on the knowledge release (checked by file hash before and after). Needs BASIRA_REAL_DATA, BASIRA_INDEX_ROOTS
and HF_HOME (see sprint8_support); skipped with that reason otherwise.

Database checks (replacement for the frozen E_HYBRID_V1 test `test_knowledge_database_unchanged`, which compares a
file hash that changes on every rebuild):
  * after a rebuild, the release must have the approved CONTENT fingerprint b18011771d…3ef66;
  * the release FILE must have the same sha256 before and after every read in this suite (nothing writes to it).
"""
import hashlib
import json
import os
import re
if os.name != 'nt':
    import resource
import subprocess
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

import sprint8_support as S8

from basira import contract
from basira.engine import Engine
from basira.engines import MODES, _ENCODER, sha256_file

APPROVED_FINGERPRINT = 'b18011771dd1fb7cb9fbb32bbed53cad8ef569ab0b617d917c969cd73a43ef66'
TOKEN = 'r' * 40
QUERIES = ['حكم صيام يوم عرفة', 'إنما الأعمال بالنيات', '2:256', 'صحيح البخاري 1', 'الرفق', 'الغلو في الدين',
           'ما حكم زكاة الحلي', 'بر الوالدين']


def _rss_mb():
    if sys.platform == 'win32':
        import psutil
        return psutil.Process().memory_info().rss / 1048576
    for line in Path('/proc/self/status').read_text().splitlines():
        if line.startswith('VmRSS:'):
            return int(line.split()[1]) / 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        S8.require_real()
        cls.data = Path(S8.REAL_DATA)
        cls.engine = Engine(cls.data)
        rid = cls.engine.store.active_id()
        cls.db_file = Path(cls.engine.store.db_path(rid))
        cls.db_sha_before = sha256_file(cls.db_file)
        from basira.http import create_server
        cls.srv = create_server(cls.engine, TOKEN, port=0)
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.port = cls.srv.server_port

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'srv'):
            cls.srv.shutdown()
            cls.srv.server_close()

    # ---------------------------------------------------------------- helpers
    def http(self, method, path, body=None):
        h = {'Host': f'127.0.0.1:{self.port}'}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
            h.update({'Content-Type': 'application/json', 'Authorization': 'Bearer ' + TOKEN})
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def check_results(self, r, mode, types=None, top_k=None):
        contract.check(r, contract.RETRIEVE_RESPONSE)
        self.assertEqual((r['engine']['used'], r['engine']['fallback']), (mode, False))
        self.assertLessEqual(sum(len(x['text']) for x in r['results']), 36000)
        self.assertEqual(len({x['document_id'] for x in r['results']}), len(r['results']))
        if top_k:
            self.assertLessEqual(len(r['results']), top_k)
        rows = self.engine._rows(self._db(), [x['document_id'] for x in r['results']])
        for x in r['results']:
            row = rows[x['document_id']]
            for f in ('text', 'title', 'reference', 'source_id', 'original_url', 'text_hash', 'content_hash',
                      'material_type', 'language'):
                self.assertEqual(x[f], row[f], (mode, f))
            self.assertTrue(row['enabled'])
            self.assertEqual(hashlib.sha256(x['text'].encode('utf-8')).hexdigest(), x['text_hash'])
            meta = json.loads(row['metadata'])
            self.assertEqual(x['metadata'], meta)
            if types:
                self.assertIn(x['material_type'], types)
            if x['material_type'] == 'hadith_text':
                self.assertEqual(x['grades'], [g for g in meta.get('grades') or [] if g['status'] == 'active'])
            else:
                self.assertIsNone(x['grades'])
            if x['material_type'] == 'quran_text':
                self.assertRegex(x['reference'], r'^\d{1,3}:\d{1,3}$')
            if x['material_type'] == 'fatwa':
                self.assertRegex(x['reference'], r'^binbaz\.org\.sa fatwa \d+$')
            self.assertTrue(x['source_name'] and x['attribution'])
            b = x['match']['best_chunk']
            if b:
                self.assertTrue(0 <= b['char_start'] <= b['char_end'] <= len(x['text']))

    def _db(self):
        from basira import knowledge as K
        if not hasattr(self, '_con'):
            self._con = K.connect_readonly(self.db_file)
        return self._con

    # ---------------------------------------------------------------- tests
    def test_01_content_fingerprint_after_rebuild(self):
        st = self.engine.engine_status()
        self.assertTrue(all(st['engines'][m]['available'] for m in MODES), st)
        from basira_sem import kb
        con = kb.open_ro(str(self.db_file))
        try:
            fp = kb.knowledge_fingerprint(con)
        finally:
            con.close()
        self.assertEqual((fp['sha256'], fp['documents']), (APPROVED_FINGERPRINT, 71837))

    def test_02_http_three_engines(self):
        for mode in MODES:
            for q in QUERIES:
                code, r = self.http('POST', '/v2/evidence/retrieve', {'query': q, 'top_k': 10, 'engine': mode})
                self.assertEqual(code, 200, (mode, q, r))
                self.check_results(r, mode, top_k=10)
                if r['results']:
                    ids = [x['document_id'] for x in r['results'][:3]]
                    code, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': r['retrieval_id'],
                                                                          'document_ids': ids})
                    self.assertEqual((code, v['allowed']), (200, True))
                    contract.check(v, contract.VALIDATE_RESPONSE)
        code, r = self.http('POST', '/v2/evidence/retrieve', {'query': 'الصلاة', 'engine': 'bm25'})
        self.assertEqual((code, r['error']), (400, 'invalid_request'))
        code, r = self.http('POST', '/v2/evidence/retrieve', {'query': 'الصلاة'})      # prototype-2 body
        self.assertEqual((code, r['engine']['used'], r['engine']['requested']), (200, 'lexical', None))

    def test_03_filters_all_engines(self):
        for mode in MODES:
            for t in (['quran_text'], ['hadith_text'], ['fatwa'], ['hadith_text', 'fatwa']):
                code, r = self.http('POST', '/v2/evidence/retrieve',
                                    {'query': 'الصبر على البلاء', 'top_k': 10, 'engine': mode, 'material_types': t})
                self.assertEqual(code, 200)
                self.check_results(r, mode, types=t, top_k=10)
            r = self.http('POST', '/v2/evidence/retrieve', {'query': 'x', 'engine': mode,
                                                            'material_types': ['law']})[1]
            self.assertEqual(r['error'], 'invalid_request')

    def test_04_references(self):
        for mode in ('lexical', 'hybrid'):
            r = self.http('POST', '/v2/evidence/retrieve', {'query': '2:256', 'engine': mode})[1]
            self.assertEqual((r['results'][0]['document_id'], r['reference']['status']), ('quran:2:256', 'resolved'))
            self.assertEqual(r['results'][0]['text'], self.engine._rows(self._db(), ['quran:2:256'])['quran:2:256']['text'])
            r = self.http('POST', '/v2/evidence/retrieve', {'query': '2:400', 'engine': mode})[1]
            self.assertEqual((r['results'], r['reference']['status']), ([], 'not_found'))   # never a substitute
        r = self.http('POST', '/v2/evidence/retrieve', {'query': '2:256', 'engine': 'hybrid'})[1]
        self.assertEqual((r['engine']['route'], r['engine']['semantic_invoked']), ('lexical_only', False))
        r = self.http('POST', '/v2/evidence/retrieve', {'query': '2:256', 'engine': 'semantic'})[1]
        # Sprint 8 closeout (owner decision): E_SEMANTIC_V2 handles references (was: reference null, dense hits)
        self.assertEqual(([x['document_id'] for x in r['results']], r['reference']['status'], r['engine']['engine_id'],
                          r['engine']['semantic_invoked']), (['quran:2:256'], 'resolved', 'E_SEMANTIC_V2', False))

    def test_05_engines_stats_openapi(self):
        code, st = self.http('GET', '/engines')
        self.assertEqual(code, 200)
        contract.check(st, contract.ENGINES_RESPONSE)
        self.assertEqual(st['default_engine'], 'lexical')
        code, s = self.http('GET', '/stats')
        contract.check(s, contract.STATS)
        self.assertFalse(s['model_connected'])
        code, doc = self.http('GET', '/openapi.json')
        committed = json.loads((S8.ROOT / 'docs' / 'openapi.json').read_text(encoding='utf-8'))
        self.assertEqual(doc, committed)

    def test_06_mcp_stdio_real(self):
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
        for i, mode in enumerate(MODES):
            msgs.append({'jsonrpc': '2.0', 'id': 10 + i, 'method': 'tools/call', 'params': {
                'name': 'search_knowledge', 'arguments': {'query': 'بر الوالدين', 'top_k': 5, 'engine': mode}}})
        msgs.append({'jsonrpc': '2.0', 'id': 20, 'method': 'tools/call', 'params': {
            'name': 'search_knowledge', 'arguments': {'query': 'x', 'engine': 'dense'}}})
        code, out, err = S8.cli(self.data, 'mcp', input_text=''.join(json.dumps(m) + '\n' for m in msgs))
        self.assertEqual(code, 0, err[-1000:])
        lines = out.strip().splitlines() if isinstance(out, str) else [json.dumps(out)]
        resp = {r['id']: r for r in map(json.loads, lines)}
        tools = resp[2]['result']['tools']
        self.assertEqual(tools[0]['inputSchema']['properties']['engine']['enum'], list(MODES))
        for i, mode in enumerate(MODES):
            res = resp[10 + i]['result']
            self.assertFalse(res['isError'], res)
            body = json.loads(res['content'][0]['text'])
            self.check_results(body, mode, top_k=5)
        self.assertTrue(resp[20]['result']['isError'])

    def test_07_cli_real(self):
        for mode in MODES:
            code, r, err = S8.cli(self.data, 'search', 'الغلو في الدين', '--engine', mode, '--top-k', '4',
                                  '--type', 'fatwa')
            self.assertEqual(code, 0, err[-800:])
            self.check_results(r, mode, types=['fatwa'], top_k=4)
            self.assertEqual(r['profile'], 'internal')
        code, r, _ = S8.cli(self.data, 'search', 'x', '--engine', 'semantic2')
        self.assertEqual(code, 2)
        code, st, _ = S8.cli(self.data, 'engines')
        self.assertEqual((code, st['engines']['lexical']['default']), (0, True))
        code, st, _ = S8.cli(self.data, 'index', 'status')
        self.assertEqual((code, st['state'], st['knowledge_fingerprint']), (0, 'ready', APPROVED_FINGERPRINT))

    def test_08_same_interface_same_result(self):
        """HTTP, MCP-style call_tool and the CLI share one implementation: identical ranked ids per engine."""
        for mode in MODES:
            h = [x['document_id'] for x in self.http('POST', '/v2/evidence/retrieve',
                                                     {'query': 'فضل الصدقة', 'top_k': 7, 'engine': mode})[1]['results']]
            c = [x['document_id'] for x in contract.call_tool(self.engine, 'search_knowledge', {
                'query': 'فضل الصدقة', 'top_k': 7, 'engine': mode}, 'claude')['results']]
            self.assertEqual(h, c, mode)

    def test_09_repeated_loading(self):
        """Many calls and a second Engine in the same process: the model is loaded once (shared), each Engine loads
        its index once, and memory does not grow with repeated use."""
        for q in QUERIES:
            for mode in MODES:
                self.http('POST', '/v2/evidence/retrieve', {'query': q, 'engine': mode})
        loads = _ENCODER['loads']
        e2 = Engine(self.data)
        rss = []
        for _ in range(4):
            for q in QUERIES:
                for mode in MODES:
                    contract.call_tool(e2, 'search_knowledge', {'query': q, 'engine': mode}, 'internal')
            rss.append(_rss_mb())
        self.assertEqual((loads, _ENCODER['loads']), (1, 1))
        for e in (self.engine, e2):
            self.assertEqual(len([x for x in e.engines.events if x.get('engine') == 'semantic_index']), 1)
        # the process-wide model may have been loaded by an earlier suite in the same run: at most one load in total
        self.assertLessEqual(sum(x.get('engine') == 'embedding_model' for e in (self.engine, e2) for x in e.engines.events), 1)
        self.assertLess(rss[-1] - rss[0], 64, f'RSS after each round: {rss}')

    def test_10_s81_filter_and_reference_conflict_all_interfaces(self):
        """S8.1: filtered lexical / hybrid = V2 engines (filter during candidate generation), unfiltered = V1; a
        reference of another material type gives type_mismatch and no documents, through HTTP, MCP and CLI."""
        for mode in ('lexical', 'hybrid'):
            code, r = self.http('POST', '/v2/evidence/retrieve', {'query': 'الصبر على البلاء', 'top_k': 10, 'engine': mode,
                                                                  'material_types': ['quran_text']})
            self.assertEqual(code, 200)
            self.check_results(r, mode, types=['quran_text'], top_k=10)
            self.assertEqual(len(r['results']), 10, mode)          # 6 before S8.1 (filter after ranking)
            self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']),
                             ({'lexical': 'E_LEXICAL_V2', 'hybrid': 'E_HYBRID_V2'}[mode], 'candidate_generation'))
            r = self.http('POST', '/v2/evidence/retrieve', {'query': 'الصبر على البلاء', 'top_k': 10, 'engine': mode})[1]
            self.assertEqual((r['engine']['engine_id'], r['engine']['filter_stage']),
                             ({'lexical': 'E_LEXICAL_V1', 'hybrid': 'E_HYBRID_V1'}[mode], None))
            for q, t in (('2:255', ['hadith_text']), ('2:255', ['fatwa', 'hadith_text']),
                         ('البخاري رقم 1', ['quran_text'])):
                code, r = self.http('POST', '/v2/evidence/retrieve', {'query': q, 'engine': mode, 'material_types': t})
                contract.check(r, contract.RETRIEVE_RESPONSE)
                self.assertEqual((code, r['status'], r['results'], r['reference']['status'], r['ranking']['method']),
                                 (200, 'no_evidence', [], 'type_mismatch', 'reference_type_mismatch'), (mode, q, t))
                self.assertFalse(r['engine']['semantic_invoked'])
            r = self.http('POST', '/v2/evidence/retrieve', {'query': '2:255', 'engine': mode,
                                                            'material_types': ['quran_text']})[1]
            self.assertEqual((r['results'][0]['document_id'], r['reference']['status']), ('quran:2:255', 'resolved'))
            self.check_results(r, mode, types=['quran_text'])
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'}]
        for i, mode in enumerate(('lexical', 'hybrid')):
            msgs.append({'jsonrpc': '2.0', 'id': 10 + i, 'method': 'tools/call', 'params': {
                'name': 'search_knowledge', 'arguments': {'query': '2:255', 'engine': mode,
                                                          'material_types': ['hadith_text']}}})
            msgs.append({'jsonrpc': '2.0', 'id': 20 + i, 'method': 'tools/call', 'params': {
                'name': 'search_knowledge', 'arguments': {'query': 'الصبر على البلاء', 'top_k': 5, 'engine': mode,
                                                          'material_types': ['quran_text']}}})
        code, out, err = S8.cli(self.data, 'mcp', input_text=''.join(json.dumps(m) + '\n' for m in msgs))
        self.assertEqual(code, 0, err[-1000:])
        resp = {r['id']: r for r in map(json.loads, out.strip().splitlines())}
        for i, mode in enumerate(('lexical', 'hybrid')):
            body = json.loads(resp[10 + i]['result']['content'][0]['text'])
            self.assertEqual((body['results'], body['reference']['status']), ([], 'type_mismatch'))
            body = json.loads(resp[20 + i]['result']['content'][0]['text'])
            self.check_results(body, mode, types=['quran_text'], top_k=5)
            self.assertEqual(len(body['results']), 5)
        for mode in ('lexical', 'hybrid'):
            code, r, err = S8.cli(self.data, 'search', '2:255', '--engine', mode, '--type', 'hadith_text')
            self.assertEqual(code, 0, err[-800:])
            self.assertEqual((r['results'], r['reference']['status']), ([], 'type_mismatch'))
            code, r, err = S8.cli(self.data, 'search', 'الصبر على البلاء', '--engine', mode, '--type', 'quran_text',
                                  '--top-k', '5')
            self.assertEqual(code, 0, err[-800:])
            self.check_results(r, mode, types=['quran_text'], top_k=5)
            self.assertEqual(len(r['results']), 5)

    def test_11_semantic_v2_references_all_interfaces(self):
        """Sprint 8 closeout: E_SEMANTIC_V2 reference guard over HTTP, MCP and CLI; ordinary queries unchanged."""
        cases = [('2:255', [], 'resolved', ['quran:2:255']), ('2:255', ['quran_text'], 'resolved', ['quran:2:255']),
                 ('2:255', ['hadith_text'], 'type_mismatch', []), ('البخاري رقم 1', ['fatwa'], 'type_mismatch', []),
                 ('2:999', [], 'not_found', []), ('صحيح مسلم رقم 2564', [], 'ambiguous', [])]
        for q, t, status, ids in cases:
            code, r = self.http('POST', '/v2/evidence/retrieve', {'query': q, 'engine': 'semantic', 'material_types': t})
            self.assertEqual(code, 200)
            self.check_results(r, 'semantic', types=t or None)
            self.assertEqual(([x['document_id'] for x in r['results']], r['reference']['status'],
                              r['engine']['engine_id'], r['engine']['semantic_invoked']),
                             (ids, status, 'E_SEMANTIC_V2', False), (q, t))
        frozen = {}
        for line in (S8.ROOT.parents[1] / 'frozen/E_SEMANTIC_V1/raw/E_SEMANTIC_V1_dev_rankings.jsonl').read_text(
                encoding='utf-8').splitlines():
            x = json.loads(line)
            frozen[x['query_id']] = x['ranked_ids']
        dev = {json.loads(x)['query_id']: json.loads(x)['query'] for x in
               (S8.ROOT.parents[1] / 'sprint3/queries_dev.jsonl').read_text(encoding='utf-8').splitlines() if x.strip()}
        r = self.http('POST', '/v2/evidence/retrieve', {'query': dev['Q001'], 'top_k': 3, 'engine': 'semantic'})[1]
        self.assertEqual(([x['document_id'] for x in r['results']], r['reference']['detected'], r['engine']['route']),
                         (frozen['Q001'][:3], False, 'semantic'))
        msgs = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-11-25'}},
                {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                {'jsonrpc': '2.0', 'id': 10, 'method': 'tools/call', 'params': {'name': 'search_knowledge', 'arguments': {
                    'query': '2:255', 'engine': 'semantic', 'material_types': ['hadith_text']}}},
                {'jsonrpc': '2.0', 'id': 11, 'method': 'tools/call', 'params': {'name': 'search_knowledge', 'arguments': {
                    'query': '2:255', 'engine': 'semantic'}}}]
        code, out, err = S8.cli(self.data, 'mcp', input_text=''.join(json.dumps(m) + '\n' for m in msgs))
        self.assertEqual(code, 0, err[-1000:])
        resp = {r['id']: r for r in map(json.loads, out.strip().splitlines())}
        b = json.loads(resp[10]['result']['content'][0]['text'])
        self.assertEqual((b['results'], b['reference']['status']), ([], 'type_mismatch'))
        b = json.loads(resp[11]['result']['content'][0]['text'])
        self.assertEqual([x['document_id'] for x in b['results']], ['quran:2:255'])
        code, r, err = S8.cli(self.data, 'search', '2:999', '--engine', 'semantic')
        self.assertEqual((code, r['results'], r['reference']['status']), (0, [], 'not_found'), err[-500:])

    def test_99_release_file_unchanged_by_reads(self):
        self.assertEqual(sha256_file(self.db_file), self.db_sha_before)


if __name__ == '__main__':
    unittest.main()
