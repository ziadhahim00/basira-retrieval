"""Contract prototype-3 (was prototype-2) across HTTP, MCP, CLI and the Python client (temporary test release).

Sprint 8 copy of the Sprint 2 suite. Assertions changed ONLY where the owner-approved contract or default engine
changed on purpose; each is marked `Sprint 8:` with the reason (see P01_SPRINT_08_FINAL_REPORT.md §8.3)."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from support import ROOT, synthetic_hadith_record as H, test_store, write_batch

from basira import contract, ingest, mcp
from basira.engine import Engine
from basira.errors import ContractError
from basira.http import create_server

TOKEN = 'test-token-' + 'x' * 40
BAD_SEARCH = [
    ({'query': 'x', 'material_types': False}, '$.material_types'), ({'query': 'x', 'material_types': 0}, '$.material_types'),
    ({'query': 'x', 'material_types': ''}, '$.material_types'), ({'query': 'x', 'material_types': {}}, '$.material_types'),
    ({'query': 'x', 'material_types': None}, '$.material_types'),
    ({'query': 'x', 'material_types': 'quran_text'}, '$.material_types'),
    ({'query': 'x', 'material_types': [1]}, '$.material_types[0]'),
    ({'query': 'x', 'material_types': ['quran_text', 'quran_text']}, '$.material_types'),
    ({'query': 'x', 'material_types': ['quran']}, '$.material_types'),
    ({'query': 'x', 'material_types': ['research_paper']}, '$.material_types'),
    ({'query': 'x', 'jurisdiction': 'SA'}, '$.jurisdiction'), ({'query': 'x', 'jurisdiction': None}, '$.jurisdiction'),
    ({'query': 'x', 'top_k': 0}, '$.top_k'), ({'query': 'x', 'top_k': 21}, '$.top_k'), ({'query': 'x', 'top_k': True}, '$.top_k'),
    ({'query': 'x', 'top_k': '5'}, '$.top_k'), ({'query': 'x', 'top_k': 5.0}, '$.top_k'),
    ({'query': ''}, '$.query'), ({'query': '   '}, '$.query'), ({'query': 'x' * 4001}, '$.query'), ({'query': 7}, '$.query'),
    ({}, '$.query'), ({'query': 'x', 'extra': 1}, '$.extra'), ([], '$'),
]
BAD_VALIDATE = [({'retrieval_id': 'r', 'chunk_ids': ['a']}, '$.chunk_ids'), ({'retrieval_id': 'r', 'document_ids': []}, '$.document_ids'),
                ({'retrieval_id': 'r', 'document_ids': ['a', 'a']}, '$.document_ids'),
                ({'retrieval_id': 'r', 'document_ids': ['a'] * 21}, '$.document_ids'),
                ({'retrieval_id': '', 'document_ids': ['a']}, '$.retrieval_id'), ({'document_ids': ['a']}, '$.retrieval_id')]


def load_client_module():
    spec = importlib.util.spec_from_file_location('basira_example_client', ROOT / 'examples' / 'client.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = test_store()
        cls.engine = Engine(cls.store.root)
        cls.server = create_server(cls.engine, TOKEN, port=0)
        cls.port = cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.opener = build_opener(ProxyHandler({}))
        (cls.store.root / 'reader-token.txt').write_text(TOKEN, encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def http(self, method, path, body=None, token=TOKEN, headers=None, raw=None):
        h = {'Content-Type': 'application/json'}
        if token:
            h['Authorization'] = 'Bearer ' + token
        h.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = Request(f'http://127.0.0.1:{self.port}{path}', data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=15) as r:
                ctype, payload = r.headers.get('Content-Type'), r.read()
                return r.status, (json.loads(payload) if 'json' in ctype else payload.decode())
        except HTTPError as e:
            return e.code, json.loads(e.read())

    def search(self, **args):
        return self.http('POST', '/v2/evidence/retrieve', args)

    # ------------------------------------------------------------ input validation, all interfaces
    def test_invalid_inputs_identical_everywhere(self):
        state = {}
        mcp.handle(self.engine, state, json.dumps({'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {}}))
        for tool, path, cases in (('search_knowledge', '/v2/evidence/retrieve', BAD_SEARCH),
                                  ('validate_evidence', '/v2/evidence/validate', BAD_VALIDATE)):
            for args, field in cases:
                with self.subTest(tool=tool, args=str(args)[:80]):
                    with self.assertRaises(ContractError) as cm:
                        contract.call_tool(self.engine, tool, args, 'claude')
                    self.assertTrue(cm.exception.field.startswith(field), (cm.exception.field, field))
                    code, body = self.http('POST', path, args)
                    self.assertEqual(code, 400)
                    self.assertEqual(body['detail'], cm.exception.detail)
                    contract.check(body, contract.ERROR)
                    resp = mcp.handle(self.engine, state, json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                                                      'params': {'name': tool, 'arguments': args}}))
                    self.assertTrue(resp['result']['isError'])
                    self.assertEqual(resp['result']['content'][0]['text'], 'Invalid arguments: ' + cm.exception.detail)

    def test_jurisdiction_rejected_with_clear_message(self):
        code, body = self.search(query='الصلاة', jurisdiction='SA')
        self.assertEqual((code, body['error']), (400, 'unsupported_parameter'))
        self.assertIn('not supported', body['detail'])

    def test_material_types_empty_or_missing_means_all(self):
        a = self.search(query='الله', top_k=20)[1]
        b = self.search(query='الله', top_k=20, material_types=[])[1]
        self.assertEqual([x['document_id'] for x in a['results']], [x['document_id'] for x in b['results']])
        self.assertGreater(len({x['material_type'] for x in a['results']}), 1)

    def test_type_filtering(self):
        for t in ('quran_text', 'hadith_text', 'fatwa'):
            code, body = self.search(query='الله', top_k=10, material_types=[t])
            self.assertEqual(code, 200)
            self.assertTrue(body['results'])
            self.assertEqual({x['material_type'] for x in body['results']}, {t})

    def test_quran_reference_example(self):
        code, body = self.search(query='2:256', top_k=8, material_types=['quran_text'])
        # Sprint 8: default engine is E_LEXICAL_V1 (E4 reference + lexical fill, owner-approved): the target comes
        # first and lexical fill follows; E0 returned the target alone.
        self.assertEqual(body['results'][0]['document_id'], 'quran:2:256')
        self.assertEqual(body['ranking']['method'], 'exact_reference_plus_lexical')
        self.assertEqual(body['reference'], {'detected': True, 'status': 'resolved'})
        code, body = self.search(query='2:256', top_k=8, material_types=['fatwa'])
        # Sprint 8: the fill may contain fatwas that match the bare numbers (known pending E_LEXICAL_V1 item "skip
        # lexical fill for bare numeric references"); the resolved verse itself is never returned under a fatwa filter.
        self.assertNotIn('quran:2:256', [x['document_id'] for x in body['results']])
        self.assertEqual({x['material_type'] for x in body['results']} - {'fatwa'}, set())
        code, body = self.search(query='من في', top_k=3)
        self.assertEqual(code, 200)
        code, body = self.search(query='؟؟؟', top_k=3)
        self.assertEqual(body['ranking']['method'], 'no_searchable_terms')     # B6

    # ------------------------------------------------------------ responses and references
    def test_response_schema_and_references(self):
        code, body = self.search(query='الغلو في الدين', top_k=10, material_types=['fatwa'])
        self.assertEqual(code, 200)
        contract.check(body, contract.RETRIEVE_RESPONSE)
        self.assertEqual(body['contract_version'], 'prototype-3')     # Sprint 8: additive contract version
        f = body['results'][0]
        self.assertRegex(f['document_id'], r'^fatwa:binbaz\.org\.sa:\d+$')
        self.assertRegex(f['reference'], r'^binbaz\.org\.sa fatwa \d+$')
        self.assertEqual(f['reference'].split()[-1], f['document_id'].split(':')[-1])
        self.assertRegex(f['legacy']['legacy_id'], r'^fatwa:[0-9a-f]+$')          # old id still traceable
        self.assertEqual(f['source_id'], 'src.binbaz')
        code, body = self.search(query='الرحمن', top_k=5, material_types=['hadith_text'])
        for item in body['results']:
            self.assertIsInstance(item['grades'], list)
            for g in item['grades']:
                self.assertNotRegex(g['original_grade'] or '', r'^\s*حكم\s*:?\s*$')
        code, body = self.search(query='الرحمن', top_k=3, material_types=['quran_text'])
        self.assertIsNone(body['results'][0]['grades'])

    def test_graded_hadith_returns_grades(self):
        from contextlib import closing
        from basira import knowledge as K
        rid = self.store.active_id()
        with closing(K.connect_readonly(self.store.db_path(rid))) as db:
            rows = db.execute("SELECT d.* FROM documents d WHERE d.document_id IN "
                              "(SELECT document_id FROM hadith_grades WHERE original_grade IS NOT NULL) LIMIT 5").fetchall()
            self.assertTrue(rows)
            for row in rows:
                expected = [json.loads(r[0]) for r in db.execute(
                    'SELECT record FROM hadith_grades WHERE document_id=? ORDER BY position', (row['document_id'],))]
                item = self.engine._result(row, json.loads(row['metadata']), self.engine._source_names(rid, db))
                # Sprint 8: rank and match are added per response by retrieve(), not by the row mapper
                contract.check(dict(item, rank=1, match=dict.fromkeys(
                    ('lexical_rank', 'semantic_rank', 'semantic_score', 'fusion_score', 'best_chunk'))), contract.RESULT)
                self.assertEqual(item['grades'], expected)
                self.assertTrue(all(g['original_grade'] != 'حكم :' for g in item['grades']))

    def test_validate_flow_expiry_and_release_mismatch(self):
        _, r = self.search(query='الرحمن الرحيم', top_k=2)
        ids = [x['document_id'] for x in r['results']]
        code, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': r['retrieval_id'], 'document_ids': ids})
        self.assertEqual((code, v['allowed']), (200, True))
        contract.check(v, contract.VALIDATE_RESPONSE)
        _, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': r['retrieval_id'], 'document_ids': ['quran:9:9']})
        self.assertEqual((v['allowed'], v['results'][0]['reason']), (False, 'not_in_receipt'))
        _, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': 'basira-unknown', 'document_ids': ids})
        self.assertEqual(v['reason'], 'invalid_or_expired_receipt')
        old, _ = self.engine.runtime.issue(self.store.active_id(), 'claude', [],
                                           clock=datetime.now(timezone.utc) - timedelta(minutes=10, seconds=1))
        _, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': old, 'document_ids': ids})
        self.assertEqual(v['reason'], 'invalid_or_expired_receipt')
        ingest.run_batch_file(self.store, write_batch(self.store.root.parent / 'c.jsonl', [H('CT1')]))
        _, v = self.http('POST', '/v2/evidence/validate', {'retrieval_id': r['retrieval_id'], 'document_ids': ids})
        self.assertEqual((v['allowed'], v['reason']), (False, 'release_changed'))
        contract.check(v, contract.VALIDATE_RESPONSE)

    # ------------------------------------------------------------ HTTP specifics + OpenAPI
    def test_http_errors(self):
        self.assertEqual(self.http('POST', '/v2/evidence/retrieve', {'query': 'x'}, token=None)[0], 401)
        self.assertEqual(self.http('POST', '/v2/evidence/retrieve', {'query': 'x'}, token='wrong' * 10)[0], 401)
        self.assertEqual(self.http('POST', '/v2/evidence/retrieve', raw=b'{bad', )[0], 400)
        self.assertEqual(self.http('POST', '/v2/evidence/retrieve', {'query': 'x'}, headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.http('POST', '/v2/evidence/retrieve', raw=b'x' * 70000)[0], 413)
        self.assertEqual(self.http('POST', '/v2/grades', {'x': 1})[0], 404)
        self.assertEqual(self.http('GET', '/admin')[0], 404)
        self.assertEqual(self.http('GET', '/stats', headers={'Origin': 'http://evil.example'})[0], 403)
        self.assertEqual(self.http('GET', '/stats', headers={'Host': 'evil.example'})[0], 403)
        code, body = self.http('POST', '/v1/evidence/retrieve', {'query': 'x'})
        self.assertEqual((code, body['replacement']), (410, '/v2/evidence/retrieve'))

    def test_openapi_matches_implementation(self):
        code, doc = self.http('GET', '/openapi.json')
        self.assertEqual(code, 200)
        self.assertEqual(doc, json.loads(json.dumps(contract.openapi(self.engine.material_types()))))
        committed = json.loads((ROOT / 'docs' / 'openapi.json').read_text(encoding='utf-8'))
        self.assertEqual(committed, doc)          # same registered types as the real release
        routes = {(m.upper(), p) for p, ops in doc['paths'].items() for m in ops}
        self.assertEqual(routes, {(e['method'], e['path']) for e in contract.ENDPOINTS})
        good = {'/v2/evidence/retrieve': {'query': 'الرحمن'}}
        _, r = self.search(query='الرحمن', top_k=1)
        good['/v2/evidence/validate'] = {'retrieval_id': r['retrieval_id'], 'document_ids': [r['results'][0]['document_id']]}
        for (method, path) in routes:
            op = doc['paths'][path][method.lower()]
            code, body = self.http(method, path, good.get(path, {'query': 'x'}) if method == 'POST' else None)
            self.assertIn(str(code), op['responses'], (method, path, code))
            schema = op['responses'][str(code)]['content']
            schema = schema.get('application/json', schema.get('text/html'))['schema']
            contract.check(body, schema)
            if 'requestBody' in op:
                self.assertEqual(op['security'], [{'readerToken': []}])

    def test_503_without_active_release(self):
        empty = Engine(tempfile.mkdtemp(prefix='basira-empty-'))
        server = create_server(empty, TOKEN, port=0)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            port, self.port = self.port, server.server_port
            for method, path, body in (('GET', '/health', None), ('GET', '/stats', None),
                                       ('POST', '/v2/evidence/retrieve', {'query': 'x'})):
                code, out = self.http(method, path, body)
                self.assertEqual((code, out['error'], out['retryable']), (503, 'knowledge_unavailable', True))
        finally:
            self.port = port
            server.shutdown()
            server.server_close()

    # ------------------------------------------------------------ Python client and CLI
    def test_python_client(self):
        module = load_client_module()
        client = module.BasiraClient(f'http://127.0.0.1:{self.port}', self.store.root / 'reader-token.txt')
        r = client.search('الغلو', material_types=['fatwa'], top_k=3)
        self.assertEqual(r['status'], 'evidence_available')
        self.assertTrue(client.validate(r)['allowed'])
        self.assertEqual(client.handle_tool('search_knowledge', {'query': '1:1'})['results'][0]['document_id'], 'quran:1:1')
        with self.assertRaises(module.BasiraError) as cm:
            client.search('x', jurisdiction='SA')
        self.assertEqual(cm.exception.status, 400)

    def cli(self, *args):
        p = subprocess.run([sys.executable, '-I', str(ROOT / 'launch.py'), '--data', str(self.store.root), *args],
                           capture_output=True, text=True, encoding='utf-8', timeout=120)
        return p.returncode, json.loads(p.stdout) if p.stdout.strip() else None

    def test_cli(self):
        code, r = self.cli('search', '2:256', '--type', 'quran_text', '--top-k', '3')
        self.assertEqual((code, r['results'][0]['document_id']), (0, 'quran:2:256'))   # Sprint 8: + lexical fill
        code, v = self.cli('validate', r['retrieval_id'], 'quran:2:256')
        self.assertEqual((code, v['allowed']), (0, True))
        code, e = self.cli('search', 'x', '--type', 'quran')
        self.assertEqual((code, e['field']), (2, '$.material_types'))
        code, e = self.cli('search', 'x', '--top-k', '0')
        self.assertEqual((code, e['field']), (2, '$.top_k'))
        code, s = self.cli('status')
        self.assertEqual((code, s['release']['release_id']), (0, self.store.active_id()))
        contract.check(s, contract.STATS)


class TestMCP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = test_store()
        cls.engine = Engine(cls.store.root)

    def call(self, state, obj):
        return mcp.handle(self.engine, state, obj if isinstance(obj, str) else json.dumps(obj))

    def test_errors(self):
        s = {}
        self.assertEqual(self.call(s, '{not json')['error']['code'], -32700)
        self.assertIsNone(self.call(s, '{not json')['id'])
        self.assertEqual(self.call(s, '[]')['error']['code'], -32600)
        self.assertEqual(self.call(s, {'jsonrpc': '1.0', 'id': 1, 'method': 'ping'})['error']['code'], -32600)
        self.assertEqual(self.call(s, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})['error']['code'], -32600)  # not initialized
        self.assertEqual(self.call(s, {'jsonrpc': '2.0', 'id': 1, 'method': 'ping'})['result'], {})
        self.call(s, {'jsonrpc': '2.0', 'id': 2, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}})
        self.assertEqual(self.call(s, {'jsonrpc': '2.0', 'id': 3, 'method': 'nope'})['error']['code'], -32601)
        self.assertEqual(self.call(s, {'jsonrpc': '2.0', 'id': 3, 'method': 'server/discover'})['error']['code'], -32601)
        self.assertEqual(self.call(s, {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                                       'params': {'name': 'add_grade', 'arguments': {}}})['error']['code'], -32602)
        self.assertIsNone(self.call(s, {'jsonrpc': '2.0', 'method': 'notifications/initialized'}))

    def test_version_negotiation(self):
        for asked, got in (('2025-11-25', '2025-11-25'), ('2025-06-18', '2025-06-18'), ('2025-03-26', '2025-11-25'),
                           ('2024-11-05', '2025-11-25'), ('2026-07-28', '2025-11-25'), (None, '2025-11-25')):
            r = self.call({}, {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': asked}})
            self.assertEqual(r['result']['protocolVersion'], got)

    def test_stdio_session(self):
        lines = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18',
                                                                                'capabilities': {}, 'clientInfo': {'name': 't', 'version': '0'}}},
                 {'jsonrpc': '2.0', 'method': 'notifications/initialized'}, '{broken',
                 {'jsonrpc': '2.0', 'id': 2, 'method': 'ping'}, {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/list'},
                 {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call',
                  'params': {'name': 'search_knowledge', 'arguments': {'query': '1:1', 'material_types': ['quran_text']}}}]
        inp = '\n'.join(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in lines) + '\n'
        p = subprocess.run([sys.executable, '-I', str(ROOT / 'launch.py'), '--data', str(self.store.root), 'mcp'],
                           input=inp, capture_output=True, text=True, encoding='utf-8', timeout=120)
        out = [json.loads(x) for x in p.stdout.splitlines()]
        self.assertEqual([o.get('id') for o in out], [1, None, 2, 3, 4])
        self.assertEqual(out[0]['result']['protocolVersion'], '2025-06-18')
        self.assertEqual(out[1]['error']['code'], -32700)
        tools = out[3]['result']['tools']
        self.assertEqual(tools[0]['inputSchema']['properties']['material_types']['items']['enum'],
                         ['fatwa', 'hadith_text', 'quran_text'])
        data = json.loads(out[4]['result']['content'][0]['text'])
        self.assertEqual(data['results'][0]['document_id'], 'quran:1:1')


if __name__ == '__main__':
    unittest.main()
