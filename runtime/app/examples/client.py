"""Backend-side Python client for contract prototype-3 (Python standard library only). Do not put the reader token
in browser code or model prompts. prototype-3 adds the optional `engine` argument (lexical | semantic | hybrid;
profile default) and the `engine` / `reference` / `rank` / `match` response fields; prototype-2 calls keep working
(see docs/API_REFERENCE.md)."""
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


class BasiraError(Exception):
    def __init__(self, status, body):
        super().__init__(f'{status}: {body.get("error")}: {body.get("detail")}')
        self.status, self.body = status, body


class BasiraClient:
    ROUTES = {'search_knowledge': 'retrieve', 'validate_evidence': 'validate'}

    def __init__(self, base_url='http://127.0.0.1:8770', token_file=None, timeout=120):
        # timeout: the first semantic / hybrid call loads the embedding model (~20 s on a 4-core CPU)
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        token_file = token_file or Path(__file__).resolve().parent.parent / 'data' / 'reader-token.txt'
        self.token = Path(token_file).read_text(encoding='utf-8').strip()
        self.opener = build_opener(ProxyHandler({}))     # never send local requests through a proxy

    def post(self, operation, payload):
        request = Request(self.base_url + '/v2/evidence/' + operation,
                          data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                          headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            raise BasiraError(exc.code, json.load(exc)) from None

    def search(self, query, engine=None, **filters):
        """filters: top_k (1-20), material_types (list). engine None = server profile default."""
        payload = {'query': query, **filters}
        if engine:
            payload['engine'] = engine
        return self.post('retrieve', payload)

    def engines(self):
        """Which engines can serve now, and why not (loads nothing on the server)."""
        with self.opener.open(Request(self.base_url + '/engines'), timeout=self.timeout) as response:
            return json.load(response)

    def validate(self, result, document_ids=None):
        return self.post('validate', {'retrieval_id': result['retrieval_id'],
                                      'document_ids': document_ids or [r['document_id'] for r in result['results']]})

    def handle_tool(self, name, arguments):
        """Call from an existing model tool loop; the consumer profile is fixed on the server."""
        if name not in self.ROUTES:
            raise ValueError('Unknown Basira tool')
        return self.post(self.ROUTES[name], arguments)


if __name__ == '__main__':
    import sys
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    client = BasiraClient(*sys.argv[1:3])
    print(json.dumps({m: s['available'] for m, s in client.engines()['engines'].items()}))
    result = client.search('الغلو', material_types=['fatwa'], top_k=3)          # profile default
    print(json.dumps({k: result[k] for k in ('status', 'release_id', 'ranking', 'engine')}, ensure_ascii=False))
    for item in result['results']:
        print(item['document_id'], '|', item['reference'], '|', (item['legacy'] or {}).get('legacy_id'))
    if result['results']:
        print(json.dumps(client.validate(result), ensure_ascii=False))
