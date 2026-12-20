"""Loopback HTTP adapter (stdlib). Routes and documented status codes come from contract.ENDPOINTS.
There are no write or administrative endpoints."""
import hmac
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from basira_canonical.hashing import canonical_json

from . import contract
from .engines import EngineUnavailable
from .errors import BasiraError, ContractError, KnowledgeUnavailable

MAX_BODY = 65536
ASSETS = Path(__file__).resolve().parent.parent / 'assets'
ROUTES = {(e['method'], e['path']): e for e in contract.ENDPOINTS}


def create_server(engine, token, profile='claude', port=8770):
    if not isinstance(token, str) or len(token) < 32:
        raise BasiraError('Reader token must contain at least 32 characters')

    class Handler(BaseHTTPRequestHandler):
        server_version = 'basira'
        sys_version = ''

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def log_message(self, *_):
            pass   # never log questions, tokens or evidence bodies

        def respond(self, code, data):
            body = canonical_json(data).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def error(self, code, error, detail, **extra):
            self.respond(code, dict({'error': error, 'detail': detail}, **extra))

        def trusted(self):
            expected = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
            origin = self.headers.get('Origin')
            if self.headers.get('Host') not in expected or (origin and origin != 'http://' + self.headers.get('Host', '')):
                self.error(403, 'untrusted_origin_or_host', 'Only same-origin loopback requests are accepted.')
                return False
            return True

        def route(self, method):
            path = self.path.split('?', 1)[0]
            ep = ROUTES.get((method, path))
            if ep is None:
                self.error(404, 'not_found', f'No {method} {path}. See /openapi.json.')
            return ep

        def do_GET(self):
            if not self.trusted():
                return
            ep = self.route('GET')
            if not ep:
                return
            try:
                if ep['kind'] == 'ui':
                    from .engines import DEFAULT_MODE
                    body = (ASSETS / 'index.html').read_bytes().replace(b'__DEFAULT_ENGINE__', DEFAULT_MODE.encode('ascii'))
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('X-Frame-Options', 'DENY')
                    self.end_headers()
                    self.wfile.write(body)
                elif ep['kind'] == 'health':
                    self.respond(200, engine.health())
                elif ep['kind'] == 'stats':
                    self.respond(200, engine.inspect())
                elif ep['kind'] == 'engines':
                    self.respond(200, engine.engine_status())
                elif ep['kind'] == 'openapi':
                    self.respond(200, contract.openapi(engine.material_types()))
            except (KnowledgeUnavailable, sqlite3.Error):
                self.error(503, 'knowledge_unavailable', 'No readable active knowledge release.', retryable=True)

        def do_POST(self):
            if not self.trusted():
                return
            ep = self.route('POST')
            if not ep:
                return
            if ep['kind'] == 'retired':
                self.error(410, 'contract_retired', 'prototype-1 endpoints were replaced in prototype-2.',
                           replacement=ep['replacement'])
                return
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                self.error(401, 'unauthorized', 'Missing or invalid reader token.')
                return
            if self.headers.get('Transfer-Encoding') or self.headers.get_content_type() != 'application/json':
                self.error(415, 'unsupported_media_type', 'Expected application/json with Content-Length.')
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = 0
            if not 0 < length <= MAX_BODY:
                self.error(413, 'invalid_body_size', f'Body must be 1..{MAX_BODY} bytes.')
                return
            try:
                try:
                    body = json.loads(self.rfile.read(length).decode('utf-8'))
                except (UnicodeError, ValueError):
                    raise ContractError('body is not valid UTF-8 JSON') from None
                self.respond(200, contract.call_tool(engine, ep['tool'], body, profile))
            except ContractError as exc:
                self.error(400, exc.code if exc.code in ('invalid_request', 'unsupported_parameter') else 'invalid_request',
                           exc.detail, field=exc.field)
            except EngineUnavailable as exc:
                self.error(503, 'engine_unavailable', exc.detail, engine=exc.mode, reason=exc.reason,
                           retryable=exc.retryable)
            except (KnowledgeUnavailable, sqlite3.Error):
                self.error(503, 'knowledge_unavailable', 'No readable active knowledge release.', retryable=True)

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)
