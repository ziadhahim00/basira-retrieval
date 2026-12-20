"""Command line: user commands (search, validate, status, engines, serve, mcp) and owner administration
(build, releases, ingest, types, sources, grades, verify, index). Search and validate go through
contract.call_tool exactly like HTTP and MCP."""
import argparse
import json
import secrets
import sys
from contextlib import closing
from pathlib import Path

from . import contract, ingest, grades
from . import knowledge as K
from .engine import Engine
from .engines import MODES, DEFAULT_MODE, EngineUnavailable
from .errors import BasiraError, ContractError
from .releases import ReleaseStore

ROOT = Path(__file__).resolve().parent.parent


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _json_file(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def build_parser():
    p = argparse.ArgumentParser(prog='launch.py', description='Basira unified engine (contract prototype-2)')
    p.add_argument('--data', default=str(ROOT / 'data'), help='data directory (releases, runtime.db, semantic_indexes)')
    p.add_argument('--index-root', action='append', default=[],
                   help='extra folder holding semantic indexes (repeatable; also BASIRA_INDEX_ROOTS)')
    p.add_argument('--no-torch-preflight', action='store_true',
                   help='skip the child-process torch import check before loading the model (TB-06 guard)')
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('serve', help='local HTTP API + web UI'); s.add_argument('--port', type=int, default=8770)
    s.add_argument('--open', action='store_true')
    s.add_argument('--preload', action='append', choices=MODES, default=[],
                   help='load this engine before serving (repeatable); otherwise engines load on first use')
    s = sub.add_parser('mcp', help='MCP server on stdio'); s.add_argument('--profile', default='claude')
    s.add_argument('--preload', action='append', choices=MODES, default=[])
    sub.add_parser('mcp-config', help='print an MCP client configuration')
    s = sub.add_parser('search', help='search (tool search_knowledge)'); s.add_argument('query')
    s.add_argument('--type', action='append', dest='types', help='material type (repeatable); default all')
    s.add_argument('--top-k', type=int, default=5)
    s.add_argument('--engine', choices=MODES, help=f'retrieval engine (default {DEFAULT_MODE})')
    s = sub.add_parser('validate', help='validate cited documents (tool validate_evidence)')
    s.add_argument('retrieval_id'); s.add_argument('document_ids', nargs='+')
    sub.add_parser('status', help='active release and counts')
    sub.add_parser('engines', help='retrieval engines: default, available, reason (loads nothing)')
    s = sub.add_parser('openapi', help='print or write the OpenAPI document'); s.add_argument('--out')
    # ---- administration (local only)
    s = sub.add_parser('build', help='[admin] build and activate the first release from a canonical export')
    s.add_argument('--canonical', required=True)
    s = sub.add_parser('releases', help='[admin] list / show / activate / rollback / history')
    rs = s.add_subparsers(dest='action', required=True)
    rs.add_parser('list'); rs.add_parser('history')
    x = rs.add_parser('show'); x.add_argument('release_id')
    x = rs.add_parser('activate'); x.add_argument('release_id')
    x = rs.add_parser('rollback'); x.add_argument('--to')
    s = sub.add_parser('ingest', help='[admin] import a JSONL batch as a new release')
    s.add_argument('batch'); s.add_argument('--dry-run', action='store_true'); s.add_argument('--no-activate', action='store_true')
    s = sub.add_parser('types', help='[admin] knowledge types')
    ts = s.add_subparsers(dest='action', required=True)
    ts.add_parser('list')
    x = ts.add_parser('register', help='register a declared type from a JSON spec'); x.add_argument('spec')
    x = ts.add_parser('register-future', help='register a documented future type (research_paper, law, ...)')
    x.add_argument('type_id')
    s = sub.add_parser('sources', help='[admin] sources')
    ss = s.add_subparsers(dest='action', required=True)
    ss.add_parser('list')
    x = ss.add_parser('register'); x.add_argument('entry')
    s = sub.add_parser('grades', help='[admin] manual hadith grades')
    gs = s.add_subparsers(dest='action', required=True)
    x = gs.add_parser('find', help='find a hadith by id, legacy id, reference or text'); x.add_argument('text')
    x.add_argument('--limit', type=int, default=10)
    x = gs.add_parser('show', help='all grades of a hadith (incl. superseded / removed)'); x.add_argument('document_id')
    for name in ('add', 'edit'):
        x = gs.add_parser(name)
        x.add_argument('document_id' if name == 'add' else 'grade_id')
        req = name == 'add'
        x.add_argument('--grade', required=req, help='grade text exactly as written by the source')
        x.add_argument('--scholar', required=req); x.add_argument('--source', required=req, help='book / source')
        x.add_argument('--reference', required=req, help='volume / page / number in that source')
        x.add_argument('--notes'); x.add_argument('--by', required=True, help='who records it')
        x.add_argument('--no-activate', action='store_true')
    x = gs.add_parser('remove', help='mark a manual grade entered by mistake as removed')
    x.add_argument('grade_id'); x.add_argument('--by', required=True); x.add_argument('--no-activate', action='store_true')
    s = sub.add_parser('verify', help='[admin] full integrity check of the active release (read-only)')
    s = sub.add_parser('index', help='[admin] semantic index for the active release (E_SEMANTIC_V1 configuration)')
    xs = s.add_subparsers(dest='action', required=True)
    xs.add_parser('status', help='active content fingerprint and every approved-configuration index found')
    x = xs.add_parser('validate', help='full validation of the selected (or given) index against the active release')
    x.add_argument('--index')
    x = xs.add_parser('update', help='incremental update for the active release (re-encodes changed documents only)')
    x.add_argument('--from', dest='source', help='index to update from (default: the newest approved-config index)')
    x.add_argument('--out', help='output root (default <data>/semantic_indexes)')
    x = xs.add_parser('build', help='full build for the active release (~53 min on 4 CPU cores; resumable)')
    x.add_argument('--out', help='output root (default <data>/semantic_indexes)')
    x.add_argument('--batch-size', type=int, default=16)
    s = sub.add_parser('restore', help='[admin] rebuild a release into an EMPTY --data dir from the canonical export + journal')
    s.add_argument('--canonical', required=True); s.add_argument('--journal', required=True, help='<old data>/journal')
    s.add_argument('--target', help='release id to restore (default: the active release of the journal\'s data dir)')
    return p


def run(argv=None):
    a = build_parser().parse_args(argv)
    data = Path(a.data)
    store = ReleaseStore(data)
    if a.command == 'build':
        m = store.create(None, kind='initial_build', from_scratch=lambda path, rid: K.build_from_canonical(
            a.canonical, path, rid, progress=lambda msg: print(msg, file=sys.stderr, flush=True)))
        return {k: m[k] for k in ('release_id', 'counts', 'validation', 'db_bytes', 'db_sha256')}
    if a.command == 'releases':
        if a.action == 'list':
            return store.list()
        if a.action == 'history':
            return store.history()
        if a.action == 'show':
            return store.manifest(a.release_id)
        if a.action == 'activate':
            store.activate(a.release_id)
            return store.active()
        return {'rolled_back_to': store.rollback(a.to), 'active': store.active()}
    if a.command == 'ingest':
        return ingest.run_batch_file(store, a.batch, dry_run=a.dry_run, activate=not a.no_activate)
    if a.command == 'types':
        if a.action == 'list':
            with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
                return [{'type_id': r['type_id'], 'version': r['version'], 'operational': bool(r['operational']),
                         'origin': r['origin']} for r in db.execute('SELECT * FROM types ORDER BY type_id')]
        from .typespecs import future_type_json
        spec = _json_file(a.spec) if a.action == 'register' else future_type_json(a.type_id)
        m = ingest.register_type(store, spec)
        return {'release_id': m['release_id'], 'change_summary': m['change_summary']}
    if a.command == 'sources':
        if a.action == 'list':
            with closing(K.connect_readonly(store.db_path(store.active_id()))) as db:
                return [json.loads(r[0]) for r in db.execute('SELECT record FROM sources ORDER BY source_id')]
        m = ingest.register_source(store, _json_file(a.entry))
        return {'release_id': m['release_id'], 'change_summary': m['change_summary']}
    if a.command == 'grades':
        if a.action == 'find':
            return grades.search(Engine(data), a.text, a.limit)
        if a.action == 'show':
            return grades.show(store, a.document_id)
        if a.action == 'add':
            return grades.add(store, a.document_id, grade=a.grade, scholar=a.scholar, source=a.source,
                              reference=a.reference, notes=a.notes, recorded_by=a.by, activate=not a.no_activate)
        if a.action == 'edit':
            return grades.edit(store, a.grade_id, recorded_by=a.by, activate=not a.no_activate, grade=a.grade,
                               scholar=a.scholar, source=a.source, reference=a.reference, notes=a.notes)
        return grades.remove(store, a.grade_id, recorded_by=a.by, activate=not a.no_activate)
    if a.command == 'restore':
        from .journal import restore
        target = a.target or json.loads((Path(a.journal).parent / 'ACTIVE.json').read_text(encoding='utf-8'))['release_id']
        return restore(a.canonical, a.journal, data, target)
    if a.command == 'verify':
        rid = store.active_id()
        # FTS5 integrity-check uses INSERT. Only the disposable copy may be writable.
        import shutil
        import tempfile
        source = store.db_path(rid)
        with tempfile.TemporaryDirectory(prefix='basira-verify-') as tmp:
            copy = Path(tmp) / 'knowledge.db'
            shutil.copyfile(source, copy)
            with closing(K.connect_writable(copy)) as db:
                return dict(K.validate_release_db(db, full_hash_check=True), release_id=rid)
    engine = Engine(data, index_roots=a.index_root, preflight=not a.no_torch_preflight)
    if a.command == 'index':
        from .index_admin import run_index_command
        return run_index_command(engine, a)
    if a.command == 'status':
        return engine.inspect()
    if a.command == 'engines':
        return engine.engine_status()
    if a.command == 'search':
        args = {'query': a.query, 'top_k': a.top_k, 'material_types': a.types or []}
        if a.engine:
            args['engine'] = a.engine
        return contract.call_tool(engine, 'search_knowledge', args, 'internal')
    if a.command == 'validate':
        return contract.call_tool(engine, 'validate_evidence',
                                  {'retrieval_id': a.retrieval_id, 'document_ids': a.document_ids}, 'internal')
    if a.command == 'openapi':
        doc = contract.openapi(engine.material_types())
        if a.out:
            Path(a.out).write_text(json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf-8')
            return {'written': a.out}
        return doc
    if a.command == 'mcp-config':
        args = [str(ROOT / 'launch.py'), '--data', str(data.resolve())]
        for r in a.index_root:
            args += ['--index-root', str(Path(r).resolve())]
        return {'mcpServers': {'basira': {'command': sys.executable, 'args': args + ['mcp']}}}
    if a.command == 'mcp':
        from .mcp import serve
        for mode in a.preload:
            engine.preload(mode)
        serve(engine, a.profile)
        return None
    if a.command == 'serve':
        from .http import create_server
        engine.inspect()
        for mode in a.preload:
            print(f'Loading engine {mode}…', flush=True)
            engine.preload(mode)
        token_path = data / 'reader-token.txt'
        if not token_path.exists():
            token_path.write_text(secrets.token_urlsafe(48), encoding='utf-8')
        token = token_path.read_text(encoding='utf-8').strip()
        server = create_server(engine, token, 'claude', a.port)
        url = f'http://127.0.0.1:{server.server_port}'
        print('Basira running: ' + url, flush=True)
        print(f'Press Ctrl+C to stop. No LLM or API key is used. Default engine: {DEFAULT_MODE}; semantic and hybrid load '
              'the local embedding model on first use.', flush=True)
        if a.open:
            import webbrowser
            webbrowser.open(url + '/#token=' + token)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return None
    raise SystemExit(f'unknown command {a.command}')


def main(argv=None):
    for stream in (sys.stdout, sys.stderr, sys.stdin):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    try:
        result = run(argv)
    except ContractError as exc:
        _print({'error': exc.code, 'detail': exc.detail, 'field': exc.field})
        raise SystemExit(2)
    except EngineUnavailable as exc:
        _print({'error': exc.code, 'engine': exc.mode, 'reason': exc.reason, 'detail': exc.detail,
                'retryable': exc.retryable})
        raise SystemExit(3)
    except (BasiraError, OSError) as exc:
        _print({'error': getattr(exc, 'code', type(exc).__name__), 'detail': str(exc)})
        raise SystemExit(1)
    if result is not None:
        _print(result)
