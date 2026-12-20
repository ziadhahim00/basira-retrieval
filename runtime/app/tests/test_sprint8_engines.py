"""Sprint 8: engine selection, contract, resource rules and failure handling (temporary test stores; no real index).

Every failure test checks the same three things: a specific reason, no results from another engine, and the same
behaviour through HTTP, MCP and CLI.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from support import ROOT, test_store
import sprint8_support as S8

from basira import contract, mcp
from basira import knowledge as K
from basira.engine import Engine
from basira.engines import (APPROVED_HY9, ENGINE_IDS, FROZEN, MODES, EngineSet, EngineUnavailable, frozen_modules,
                            select_index)
from basira.errors import ContractError

TOKEN = 'x' * 40


def search(eng, query, **kw):
    return contract.call_tool(eng, 'search_knowledge', dict({'query': query}, **kw), 'internal')


class TestContract(unittest.TestCase):
    def setUp(self):
        self.store = test_store()
        self.engine = Engine(self.store.root)

    def test_engine_parameter_validation(self):
        for bad in ('LEXICAL', 'e0', '', 1, True, None, ['lexical'], 'bm25'):
            with self.assertRaises(ContractError, msg=repr(bad)):
                contract.validate_arguments('search_knowledge', {'query': 'الصلاة', 'engine': bad})
        for m in MODES:
            self.assertEqual(contract.validate_arguments('search_knowledge', {'query': 'x', 'engine': m})['engine'], m)

    def test_default_is_lexical_and_prototype2_body_still_valid(self):
        r = search(self.engine, 'الصلاة', top_k=3, material_types=[])     # a prototype-2 request body
        contract.check(r, contract.RETRIEVE_RESPONSE)
        self.assertEqual(r['engine']['requested'], None)
        self.assertEqual((r['engine']['used'], r['engine']['engine_id']), ('lexical', 'E_LEXICAL_V1'))
        self.assertFalse(r['engine']['fallback'])
        self.assertEqual(r['contract_version'], 'prototype-3')

    def test_requested_equals_used_lexical(self):
        r = search(self.engine, 'الصلاة', engine='lexical')
        self.assertEqual((r['engine']['requested'], r['engine']['used']), ('lexical', 'lexical'))
        self.assertEqual(r['engine']['semantic_invoked'], False)

    def test_reference_failures_return_nothing(self):
        for q, status in (('2:999', 'not_found'), ('سورة البقرة آية 999', 'not_found')):
            r = search(self.engine, q, engine='lexical')
            if r['reference'] and r['reference']['detected']:
                self.assertEqual(r['reference']['status'], status, q)
                self.assertEqual((r['results'], r['status']), ([], 'no_evidence'), q)

    def test_results_are_verbatim_rows(self):
        r = search(self.engine, 'الرحمن الرحيم', top_k=20, engine='lexical')
        self.assertTrue(r['results'])
        with K.connect_readonly(self.store.db_path(self.store.active_id())) as db:
            for i, x in enumerate(r['results'], 1):
                row = db.execute('SELECT * FROM documents WHERE document_id=?', (x['document_id'],)).fetchone()
                self.assertEqual(x['rank'], i)
                for f in ('text', 'title', 'reference', 'source_id', 'original_url', 'text_hash', 'content_hash'):
                    self.assertEqual(x[f], row[f], f)
                self.assertEqual(hashlib.sha256(x['text'].encode()).hexdigest(), x['text_hash'])
                self.assertEqual(x['metadata'], json.loads(row['metadata']))
        self.assertLessEqual(sum(len(x['text']) for x in r['results']), 36000)
        self.assertEqual(len({x['document_id'] for x in r['results']}), len(r['results']))

    def test_type_filter_respected(self):
        for t in ('quran_text', 'hadith_text', 'fatwa'):
            r = search(self.engine, 'الله', top_k=10, engine='lexical', material_types=[t])
            self.assertEqual({x['material_type'] for x in r['results']} - {t}, set())

    def test_receipt_and_validation_unchanged(self):
        r = search(self.engine, 'الصلاة', top_k=2)
        v = self.engine.validate(r['retrieval_id'], [x['document_id'] for x in r['results']], 'internal')
        self.assertTrue(v['allowed'])
        v = self.engine.validate(r['retrieval_id'], ['quran:1:1-not-cited'], 'internal')
        self.assertFalse(v['allowed'])

    def test_tools_and_openapi_publish_engine(self):
        tool = contract.tools(['fatwa'])[0]
        self.assertEqual(tool['inputSchema']['properties']['engine']['enum'], list(MODES))
        doc = contract.openapi(['fatwa'])
        self.assertIn('/engines', doc['paths'])
        committed = json.loads((ROOT / 'docs' / 'openapi.json').read_text(encoding='utf-8'))
        self.assertEqual(committed, json.loads(json.dumps(contract.openapi(['fatwa', 'hadith_text', 'quran_text']))))


class TestFrozenWiring(unittest.TestCase):
    def test_frozen_constants(self):
        hy, _, adapters = frozen_modules()
        self.assertEqual(hy.HY9, APPROVED_HY9)
        self.assertEqual(adapters.LEXICAL_V1_CONFIG, {'strategy': 'D', 'reference': 'e4', 'reference_fill': True})
        self.assertEqual(ENGINE_IDS, {'lexical': 'E_LEXICAL_V1', 'semantic': 'E_SEMANTIC_V1', 'hybrid': 'E_HYBRID_V1'})

    def test_frozen_code_imported_from_frozen_folders(self):
        frozen_modules()
        import basira_exp.engine, basira_hybrid.engine   # noqa: E401
        for mod, eng in ((basira_exp.engine, 'E_LEXICAL_V1'), (basira_hybrid.engine, 'E_HYBRID_V1')):
            self.assertTrue(Path(mod.__file__).resolve().is_relative_to((FROZEN / eng).resolve()), mod.__file__)

    def test_e0_dependencies_byte_identical(self):
        """The frozen lexical engine imports knowledge.py / search.py from this package: they must be the exact files
        recorded in E_LEXICAL_V1_config.json (and basira_canonical must equal the Sprint 2 copy)."""
        cfg = json.loads((FROZEN / 'E_LEXICAL_V1' / 'E_LEXICAL_V1_config.json').read_text(encoding='utf-8'))
        for name, digest in cfg['e0_unified_dependencies_sha256'].items():
            f = ROOT / 'basira' / Path(name).name
            self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(), digest, name)
        s2 = FROZEN.parent / 'sprint2' / 'basira' / 'basira_canonical'
        for f in sorted(s2.rglob('*.py')):
            mine = ROOT / 'basira_canonical' / f.relative_to(s2)
            self.assertEqual(mine.read_bytes(), f.read_bytes(), f.name)

    def test_frozen_folders_verify(self):
        for eng in ('E_LEXICAL_V1', 'E_SEMANTIC_V1', 'E_HYBRID_V1'):
            d = FROZEN / eng
            for line in (d / 'SHA256SUMS').read_text().splitlines():
                digest, name = line.split(None, 1)
                name = name.lstrip('*')
                self.assertEqual(hashlib.sha256((d / name).read_bytes()).hexdigest(), digest, f'{eng}/{name}')

    def test_no_llm_and_no_test_split(self):
        src = '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT / 'basira').glob('*.py'))
        for word in ('openai', 'anthropic', 'chat.completions', 'generate(', 'queries_test'):
            self.assertNotIn(word, src)
        tools = '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT.parent / 'tools').glob('*.py'))
        self.assertNotIn('queries_test.jsonl', tools.replace("'test' not in DEV.name", ''))


class TestResources(unittest.TestCase):
    def test_lexical_never_imports_model_code(self):
        store = test_store()
        code = ('import sys, json; sys.path[:0] = [%r]; from basira.engine import Engine; from basira import contract;'
                'e = Engine(%r); r = contract.call_tool(e, "search_knowledge", {"query": "الصلاة"}, "internal");'
                'e.inspect(); e.engine_status();'
                'print(json.dumps([m for m in ("torch", "transformers", "basira_sem.encoder", "basira_sem.index", '
                '"numpy") if m in sys.modules]))') % (str(ROOT), str(store.root))
        import subprocess
        p = subprocess.run([sys.executable, '-I', '-B', '-c', code], capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        self.assertEqual(json.loads(p.stdout.strip().splitlines()[-1]), [])

    def test_release_change_drops_release_bound_objects(self):
        store = test_store()
        eng = Engine(store.root)
        search(eng, 'الصلاة')
        first = eng.engines._lexical
        self.assertIsNotNone(first)
        from support import synthetic_hadith_record as H, write_batch
        from basira import ingest
        ingest.run_batch_file(store, write_batch(store.root.parent / 'b.jsonl', [H('RC1')]))
        r = search(eng, 'نص اصطناعي للاختبار فقط RC1')
        self.assertIsNot(eng.engines._lexical, first)
        self.assertEqual(r['release_id'], store.active_id())
        self.assertTrue(any(e['kind'] == 'release_changed' for e in eng.engines.events))

    def test_concurrent_requests_serialised(self):
        eng = Engine(test_store().root)
        out, errs = [], []

        def work(q):
            try:
                out.append(search(eng, q, top_k=5)['engine']['used'])
            except Exception as e:  # noqa: BLE001
                errs.append(e)
        ts = [threading.Thread(target=work, args=(q,)) for q in ('الصلاة', 'الزكاة', 'الصيام', 'الحج') * 3]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((errs, out), ([], ['lexical'] * 12))


class TestUnavailable(unittest.TestCase):
    """semantic / hybrid without a usable index or model: specific reason, no fallback, on every interface."""

    def setUp(self):
        self.store = test_store()
        self.env = {'BASIRA_INDEX_ROOTS': ''}

    def assert_unavailable(self, mode, reason, env=None, data=None):
        data = data or self.store.root
        code, out, err = S8.cli(data, 'search', 'الصلاة', '--engine', mode, env=dict(self.env, **(env or {})))
        self.assertEqual(code, 3, (out, err[-500:]))
        self.assertEqual((out['error'], out['engine'], out['reason']), ('engine_unavailable', mode, reason))
        self.assertNotIn('results', out)
        return out

    def test_no_index(self):
        for mode in ('semantic', 'hybrid'):
            self.assert_unavailable(mode, 'semantic_index_unavailable')
        code, out, _ = S8.cli(self.store.root, 'engines', env=self.env)
        self.assertEqual(code, 0)
        self.assertEqual(out['engines']['semantic']['reason'], 'semantic_index_unavailable')
        self.assertFalse(out['engines']['hybrid']['available'])
        self.assertTrue(out['engines']['lexical']['available'])
        code, out, _ = S8.cli(self.store.root, 'search', 'الصلاة', '--engine', 'lexical', env=self.env)
        self.assertEqual((code, out['engine']['used']), (0, 'lexical'))

    def test_incompatible_index_refused(self):
        """An approved-configuration index built for OTHER content is never used."""
        real = Path(os.environ.get('BASIRA_P01', ROOT.parents[1])) / 'sprint5' / 'semantic_indexes'
        idx = real / 'S1-multilingual-e5-small-C1-tok256-o32-v1-b18011771d'
        if not (idx / 'index_manifest.json').is_file():
            self.skipTest('real index not present')
        root = Path(tempfile.mkdtemp(prefix='idx-'))
        (root / idx.name).mkdir()
        shutil.copyfile(idx / 'index_manifest.json', root / idx.name / 'index_manifest.json')   # manifest only
        with self.assertRaises(EngineUnavailable) as cm:
            fp = EngineSet(self.store.root)
            fp.pin(self.store.active_id(), self.store.db_path(self.store.active_id()))
            select_index([root], fp.fingerprint(), verify_files=False)
        self.assertEqual(cm.exception.reason, 'semantic_index_incompatible')
        self.assert_unavailable('semantic', 'semantic_index_incompatible', env={'BASIRA_INDEX_ROOTS': str(root)})

    def test_missing_model(self):
        if not S8.semantic_ready():
            self.skipTest('semantic stack not installed')
        store = S8.semantic_test_store()
        empty = tempfile.mkdtemp(prefix='hf-empty-')
        for mode in ('semantic', 'hybrid'):
            out = self.assert_unavailable(mode, 'semantic_model_unavailable', env={'HF_HOME': empty}, data=store.root)
            self.assertIn('missing', out['detail'])

    def test_corrupt_index(self):
        if not S8.semantic_ready():
            self.skipTest('semantic stack not installed')
        store = S8.semantic_test_store()
        d = next((store.root / 'semantic_indexes').iterdir())
        with open(d / 'chunks.jsonl', 'r+b') as f:      # same size, one byte changed
            f.seek(10)
            b = f.read(1)
            f.seek(10)
            f.write(bytes([b[0] ^ 1]))
        self.assert_unavailable('semantic', 'semantic_index_corrupt', data=store.root)

    def test_http_and_mcp_report_the_same_reason(self):
        from basira.http import create_server
        saved = os.environ.get('BASIRA_INDEX_ROOTS')
        os.environ['BASIRA_INDEX_ROOTS'] = ''
        self.addCleanup(lambda: os.environ.__setitem__('BASIRA_INDEX_ROOTS', saved) if saved is not None
                        else os.environ.pop('BASIRA_INDEX_ROOTS', None))
        eng = Engine(self.store.root)
        srv = create_server(eng, TOKEN, port=0)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            port = srv.server_port
            req = urllib.request.Request(f'http://127.0.0.1:{port}/v2/evidence/retrieve', method='POST',
                                         data=json.dumps({'query': 'الصلاة', 'engine': 'hybrid'}).encode(),
                                         headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + TOKEN,
                                                  'Host': f'127.0.0.1:{port}'})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=60)
            body = json.loads(cm.exception.read())
            self.assertEqual(cm.exception.code, 503)
            self.assertEqual((body['error'], body['engine'], body['reason'], body['retryable']),
                             ('engine_unavailable', 'hybrid', 'semantic_index_unavailable', False))
            contract.check(body, contract.ERROR)
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/engines', timeout=60) as r:
                st = json.loads(r.read())
            contract.check(st, contract.ENGINES_RESPONSE)
        finally:
            srv.shutdown()
            srv.server_close()
        state = {}
        mcp.handle(eng, state, json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
                                           'params': {'protocolVersion': '2025-11-25'}}))
        r = mcp.handle(eng, state, json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {
            'name': 'search_knowledge', 'arguments': {'query': 'الصلاة', 'engine': 'semantic'}}}))
        self.assertTrue(r['result']['isError'])
        self.assertIn('semantic_index_unavailable', r['result']['content'][0]['text'])
        self.assertIn('No other engine was used', r['result']['content'][0]['text'])


if __name__ == '__main__':
    unittest.main()
