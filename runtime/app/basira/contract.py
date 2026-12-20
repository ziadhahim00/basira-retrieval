"""Contract prototype-3 (Sprint 8; additive over prototype-2): the single source for tool schemas, input validation, response schemas,
HTTP endpoint descriptions and the generated OpenAPI document. HTTP, MCP, CLI and the Python
client all go through `call_tool`, so validation is identical everywhere."""
from . import CONTRACT_VERSION, __version__
from .engines import DEFAULT_MODE, ENGINE_IDS, ENGINE_IDS_V2, MODES, SEMANTIC_ID_V2
from .errors import ContractError

MAX_QUERY = 4000
MAX_TOP_K = 20
MODE = 'local_knowledge_prototype'

# ---------------------------------------------------------------- minimal JSON Schema subset
_TYPES = {'string': str, 'object': dict, 'array': list, 'boolean': bool}


def _is_type(value, name):
    if name == 'integer':
        return type(value) is int
    if name == 'number':
        return type(value) in (int, float)
    if name == 'null':
        return value is None
    return isinstance(value, _TYPES[name])


def check(value, schema, path='$'):
    """Validate `value` against the JSON Schema subset used in this contract (type, enum, const,
    properties, required, additionalProperties, items, min/max, minLength/maxLength,
    minItems/maxItems, uniqueItems). Raises ContractError naming the offending field."""
    types = schema.get('type')
    if types is not None:
        names = types if isinstance(types, list) else [types]
        if not any(_is_type(value, t) for t in names):
            raise ContractError(f'{path}: expected {" or ".join(names)}, got {_json_type(value)}', field=path)
    if 'const' in schema and value != schema['const']:
        raise ContractError(f'{path}: expected {schema["const"]!r}', field=path)
    if 'enum' in schema and value not in schema['enum']:
        raise ContractError(f'{path}: {value!r} is not one of {schema["enum"]}', field=path)
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0) or len(value) > schema.get('maxLength', float('inf')):
            raise ContractError(f'{path}: length must be {schema.get("minLength", 0)}..{schema.get("maxLength", "∞")}', field=path)
    if type(value) in (int, float):
        if value < schema.get('minimum', float('-inf')) or value > schema.get('maximum', float('inf')):
            raise ContractError(f'{path}: must be between {schema.get("minimum")} and {schema.get("maximum")}', field=path)
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0) or len(value) > schema.get('maxItems', float('inf')):
            raise ContractError(f'{path}: expected {schema.get("minItems", 0)}..{schema.get("maxItems", "∞")} items', field=path)
        if schema.get('uniqueItems') and len({repr(x) for x in value}) != len(value):
            raise ContractError(f'{path}: items must be unique', field=path)
        if 'items' in schema:
            for i, item in enumerate(value):
                check(item, schema['items'], f'{path}[{i}]')
    if isinstance(value, dict):
        props = schema.get('properties', {})
        extra = schema.get('additionalProperties', True)
        if extra is False:      # unknown / retired fields first: their message explains the migration
            for key in value:
                if key not in props:
                    raise ContractError(_unknown_field_message(path, key), field=f'{path}.{key}',
                                        code='unsupported_parameter')
        for key in schema.get('required', ()):
            if key not in value:
                raise ContractError(f'{path}.{key}: required', field=f'{path}.{key}')
        for key, item in value.items():
            if key in props:
                check(item, props[key], f'{path}.{key}')
            elif isinstance(extra, dict):
                check(item, extra, f'{path}.{key}')
    return value


def _json_type(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    return {int: 'integer', float: 'number', str: 'string', list: 'array', dict: 'object'}.get(type(value), type(value).__name__)


RENAMED = {'chunk_ids': 'renamed to document_ids in prototype-2',
           'jurisdiction': 'not supported: the knowledge base has no jurisdiction metadata, so the filter '
                           'cannot be applied (prototype-1 accepted and silently ignored it)'}


def _unknown_field_message(path, key):
    if key in RENAMED:
        return f'{path}.{key}: {RENAMED[key]}'
    return f'{path}.{key}: unknown field'


# ---------------------------------------------------------------- tools
def search_input_schema(material_types=None):
    item = {'type': 'string', 'minLength': 1}
    if material_types is not None:
        item['enum'] = list(material_types)
    return {'type': 'object', 'additionalProperties': False, 'required': ['query'], 'properties': {
        'query': {'type': 'string', 'minLength': 1, 'maxLength': MAX_QUERY,
                  'description': 'Search text, or a Quran reference such as 2:256.'},
        'top_k': {'type': 'integer', 'minimum': 1, 'maximum': MAX_TOP_K, 'default': 5},
        'material_types': {'type': 'array', 'items': item, 'uniqueItems': True, 'maxItems': 50,
                           'description': 'Registered material types to search. Omitted or [] = all types.'},
        'engine': {'type': 'string', 'enum': list(MODES), 'default': DEFAULT_MODE,
                   'description': 'Retrieval engine: lexical (E_LEXICAL_V1; E_LEXICAL_V2 with a '
                                  'material_types filter), semantic (E_SEMANTIC_V2) or hybrid (E_HYBRID_V1; '
                                  'E_HYBRID_V2 with a filter). The response field engine.used always equals the engine '
                                  'requested; an engine that cannot serve returns an error, never another '
                                  "engine's results."}}}


VALIDATE_INPUT = {'type': 'object', 'additionalProperties': False, 'required': ['retrieval_id', 'document_ids'],
                  'properties': {
                      'retrieval_id': {'type': 'string', 'minLength': 1, 'maxLength': 200},
                      'document_ids': {'type': 'array', 'minItems': 1, 'maxItems': MAX_TOP_K, 'uniqueItems': True,
                                       'items': {'type': 'string', 'minLength': 1, 'maxLength': 300}}}}

_ANNOTATIONS = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': False, 'openWorldHint': False}


def tools(material_types=None):
    return [
        {'name': 'search_knowledge',
         'description': 'Search the Basira knowledge base (Quran, hadith, fatwas and any other registered type) '
                        'with the lexical, semantic or hybrid engine. '
                        'Results are source texts with references, not answers, not proof of applicability and not '
                        'scholarly approval. Preserve review_status and hadith grades as given; a missing grade means '
                        '"no grade recorded". Cite the source and call validate_evidence before use.',
         'inputSchema': search_input_schema(material_types), 'annotations': _ANNOTATIONS},
        {'name': 'validate_evidence',
         'description': 'Re-check that cited documents are unchanged, enabled and from the same knowledge release '
                        'as the search. Integrity, identity, release and availability only — never relevance, '
                        'scholarly or religious correctness.',
         'inputSchema': VALIDATE_INPUT, 'annotations': _ANNOTATIONS}]


TOOL_NAMES = ('search_knowledge', 'validate_evidence')


def validate_arguments(name, arguments):
    """Structural validation shared by every interface. Registered-type checks happen in the
    engine against the pinned release (types can change between releases)."""
    if name not in TOOL_NAMES:
        raise ContractError(f'unknown tool {name!r}', code='unknown_tool')
    if not isinstance(arguments, dict):
        raise ContractError(f'arguments: expected object, got {_json_type(arguments)}', field='$')
    if name == 'search_knowledge':
        check(arguments, search_input_schema(), '$')
        if not arguments['query'].strip():
            raise ContractError('$.query: must contain non-whitespace text', field='$.query')
        return {'query': arguments['query'], 'top_k': arguments.get('top_k', 5),
                'material_types': list(arguments.get('material_types', [])), 'engine': arguments.get('engine')}
    check(arguments, VALIDATE_INPUT, '$')
    if any(not x.strip() for x in [arguments['retrieval_id'], *arguments['document_ids']]):
        raise ContractError('$: identifiers must contain non-whitespace text', field='$')
    return {'retrieval_id': arguments['retrieval_id'], 'document_ids': list(arguments['document_ids'])}


def call_tool(engine, name, arguments, profile):
    args = validate_arguments(name, arguments)
    if name == 'search_knowledge':
        return engine.retrieve(profile=profile, **args)
    return engine.validate(profile=profile, **args)


# ---------------------------------------------------------------- response schemas
S, SN = {'type': 'string'}, {'type': ['string', 'null']}
GRADE = {'type': 'object', 'additionalProperties': False,
         'required': ['grade_id', 'grade', 'original_grade', 'original_field', 'scholar', 'scholar_basis', 'reference',
                      'source', 'entry_method', 'recorded_at', 'recorded_by', 'status', 'supersedes',
                      'upstream_category', 'notes'],
         'properties': {k: SN for k in ('grade', 'original_grade', 'original_field', 'scholar', 'scholar_basis',
                                         'reference', 'source', 'recorded_at', 'recorded_by', 'supersedes',
                                         'upstream_category', 'notes')}}
GRADE['properties'].update(grade_id=S, entry_method={'type': 'string', 'enum': ['imported', 'manual']},
                           status={'type': 'string', 'enum': ['active']})
LEGACY_REF = {'type': ['object', 'null'], 'additionalProperties': False,
              'required': ['legacy_id', 'reference', 'source_id', 'origin_url'],
              'properties': {'legacy_id': S, 'reference': S, 'source_id': S, 'origin_url': SN}}
RESULT = {'type': 'object', 'additionalProperties': False, 'properties': {
    'document_id': S, 'content_hash': S, 'text_hash': S, 'material_type': S, 'title': S, 'text': S,
    'reference': S, 'original_url': SN, 'source_id': S, 'source_name': S, 'attribution': S, 'language': S,
    'metadata': {'type': 'object'},
    'grades': {'type': ['array', 'null'], 'items': GRADE,
               'description': 'hadith only: active grades as recorded (imported and manual); [] = no grade recorded'},
    'review_status': S, 'review_label': S, 'inference_limits': {'type': 'array', 'items': S},
    'assessment': {'type': 'string', 'const': 'unverified_applicability'}, 'synthetic': {'type': 'boolean'},
    'prototype_only': {'type': 'boolean'}, 'legacy': LEGACY_REF,
    'rank': {'type': 'integer', 'minimum': 1, 'description': 'position in this response (1 = first)'},
    'match': {'type': 'object', 'additionalProperties': False,
              'required': ['lexical_rank', 'semantic_rank', 'semantic_score', 'fusion_score', 'best_chunk'],
              'description': "The engine's own rank signals (diagnostic only; not relevance, truth or approval). "
                             'null = not produced by the engine used.',
              'properties': {'lexical_rank': {'type': ['integer', 'null']}, 'semantic_rank': {'type': ['integer', 'null']},
                             'semantic_score': {'type': ['number', 'null']}, 'fusion_score': {'type': ['number', 'null']},
                             'best_chunk': {'type': ['object', 'null'], 'description': 'semantic engine: the chunk that '
                                            'scored highest, as character offsets into `text` (text is never cut)'}}}}}
RESULT['required'] = list(RESULT['properties'])
STRATEGIES = ['exact_reference', 'exact_reference_plus_lexical', 'lexical_coverage_ranked', 'reference_not_found',
              'reference_ambiguous', 'no_searchable_terms', 'semantic_dense', 'hybrid_fused',
              'reference_type_mismatch']
ENGINE_INFO = {'type': 'object', 'additionalProperties': False, 'properties': {
    'requested': {'type': ['string', 'null'], 'enum': [None, *MODES], 'description': 'null = not given (default used)'},
    'used': {'type': 'string', 'enum': list(MODES), 'description': 'always the requested engine (no fallback)'},
    'engine_id': {'type': 'string', 'enum': [ENGINE_IDS[m] for m in MODES] + list(ENGINE_IDS_V2.values()) + [SEMANTIC_ID_V2],
                  'description': 'V1 ids without a material-type filter; with a filter, lexical and hybrid report '
                                 'E_LEXICAL_V2 / E_HYBRID_V2 (S8.1: filter applied during candidate generation)'},
    'default_engine': {'type': 'string', 'const': DEFAULT_MODE}, 'fallback': {'type': 'boolean', 'const': False},
    'route': {'type': ['string', 'null'], 'description': 'lexical | semantic | hybrid | lexical_only (E_HYBRID_V1 '
              'serves a resolved Quran/hadith reference through its lexical path, rule Q2) | reference (E_SEMANTIC_V2 '
              'returns the resolved reference target; model not called) | reference_failed'},
    'semantic_invoked': {'type': 'boolean'}, 'index_id': SN,
    'filter_stage': {'type': ['string', 'null'], 'enum': [None, 'candidate_generation'],
                     'description': 'null = no material-type filter; candidate_generation = the filter was applied '
                                    'before ranking (all engines since S8.1)'},
    'knowledge_fingerprint': SN,
    'elapsed_ms': {'type': 'number'}}}
ENGINE_INFO['required'] = list(ENGINE_INFO['properties'])
REFERENCE_INFO = {'type': ['object', 'null'], 'description': 'Quran / hadith reference recognition (frozen E4 rules, all '
                  'engines; E_SEMANTIC_V2 since the Sprint 8 closeout). not_found / ambiguous / type_mismatch '
                  'references return no documents.',
                  'required': ['detected', 'status'], 'properties': {
                      'detected': {'type': 'boolean'},
                      'status': {'type': ['string', 'null'],
                                 'enum': [None, 'resolved', 'not_found', 'ambiguous', 'type_mismatch'],
                                 'description': 'type_mismatch (S8.1): the reference points to a material type that '
                                                'is not in material_types; no documents are returned'},
                      'candidates': {'type': 'array'},
                      'reference_material_types': {'type': 'array', 'items': S},
                      'requested_material_types': {'type': 'array', 'items': S},
                      'detail': S}}
RETRIEVE_RESPONSE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'contract_version': {'type': 'string', 'const': CONTRACT_VERSION}, 'mode': {'type': 'string', 'const': MODE},
    'status': {'type': 'string', 'enum': ['evidence_available', 'no_evidence']},
    'retrieval_id': S, 'release_id': S, 'profile': S, 'expires_at': S,
    'results': {'type': 'array', 'items': RESULT, 'maxItems': MAX_TOP_K},
    'engine': ENGINE_INFO, 'reference': REFERENCE_INFO,
    'ranking': {'type': 'object', 'additionalProperties': False, 'required': ['method', 'meaning'], 'properties': {
        'method': {'type': 'string', 'enum': STRATEGIES}, 'meaning': {'type': 'string', 'const': 'relevance_only_not_truth'}}},
    'requires_pre_use_validation': {'type': 'boolean', 'const': True}, 'answer_policy': S}}
RETRIEVE_RESPONSE['required'] = list(RETRIEVE_RESPONSE['properties'])
VALIDATE_REASONS = ['reference_unchanged', 'not_in_receipt', 'missing_changed_or_disabled']
VALIDATE_RESPONSE = {'type': 'object', 'additionalProperties': False, 'properties': {
    'contract_version': {'type': 'string', 'const': CONTRACT_VERSION}, 'mode': {'type': 'string', 'const': MODE},
    'allowed': {'type': 'boolean'}, 'release_id': S,
    'reason': {'type': ['string', 'null'], 'enum': [None, 'invalid_or_expired_receipt', 'release_changed',
                                                    'citation_not_usable']},
    'results': {'type': 'array', 'items': {'type': 'object', 'additionalProperties': False,
                                           'required': ['document_id', 'usable', 'reason'],
                                           'properties': {'document_id': S, 'usable': {'type': 'boolean'},
                                                          'reason': {'type': 'string', 'enum': VALIDATE_REASONS}}}},
    'note': S}}
VALIDATE_RESPONSE['required'] = list(VALIDATE_RESPONSE['properties'])
ERROR = {'type': 'object', 'required': ['error'], 'additionalProperties': False, 'properties': {
    'error': S, 'detail': S, 'field': SN, 'retryable': {'type': 'boolean'}, 'replacement': S,
    'engine': {'type': 'string', 'enum': list(MODES)}, 'reason': S}}
STATS = {'type': 'object', 'additionalProperties': False, 'properties': {
    'contract_version': {'type': 'string', 'const': CONTRACT_VERSION}, 'mode': {'type': 'string', 'const': MODE},
    'release': {'type': 'object', 'required': ['release_id', 'created_at'], 'properties': {
        'release_id': S, 'parent_release_id': SN, 'created_at': S}},
    'counts': {'type': 'object', 'additionalProperties': {'type': 'integer'}},
    'total': {'type': 'integer'}, 'material_types': {'type': 'array', 'items': S},
    'review_labels': {'type': 'object', 'additionalProperties': S},
    'model_connected': {'type': 'boolean', 'const': False,
                        'description': 'no language model (LLM) is connected; the embedding model of the semantic '
                                       'and hybrid engines only ranks documents and is reported under `engines`'},
    'default_engine': {'type': 'string', 'const': DEFAULT_MODE}, 'engines': {}}}
STATS['required'] = list(STATS['properties'])
ENGINE_STATUS = {'type': 'object', 'additionalProperties': False, 'properties': {
    'engine_id': S, 'default': {'type': 'boolean'}, 'loaded': {'type': 'boolean'}, 'available': {'type': 'boolean'},
    'requires_model': {'type': 'boolean'}, 'model': SN, 'index_id': SN,
    'reason': {'type': ['string', 'null'], 'enum': [None, 'semantic_dependencies_missing', 'semantic_model_unavailable',
                                                    'semantic_index_unavailable', 'semantic_index_incompatible',
                                                    'semantic_index_corrupt', 'semantic_runtime_unavailable']},
    'detail': SN}}
ENGINE_STATUS['required'] = list(ENGINE_STATUS['properties'])
ENGINES = {'type': 'object', 'additionalProperties': False, 'required': list(MODES),
           'properties': {m: ENGINE_STATUS for m in MODES}}
STATS['properties']['engines'] = ENGINES
ENGINES_RESPONSE = {'type': 'object', 'additionalProperties': False,
                    'required': ['contract_version', 'release_id', 'default_engine', 'engines'], 'properties': {
                        'contract_version': {'type': 'string', 'const': CONTRACT_VERSION}, 'release_id': S,
                        'default_engine': {'type': 'string', 'const': DEFAULT_MODE}, 'engines': ENGINES}}
HEALTH = {'type': 'object', 'additionalProperties': False, 'required': ['status', 'service', 'contract_version', 'release_id'],
          'properties': {'status': {'type': 'string', 'const': 'ok'}, 'service': {'type': 'string', 'const': 'basira'},
                         'contract_version': {'type': 'string', 'const': CONTRACT_VERSION}, 'release_id': S}}

# ---------------------------------------------------------------- HTTP endpoints (routing + OpenAPI)
_E = lambda d: {'description': d, 'content': {'application/json': {'schema': ERROR}}}
COMMON_ERRORS = {'403': _E('Host or Origin header is not the local server (DNS-rebinding / cross-site protection).'),
                 '404': _E('Unknown path.')}
POST_ERRORS = {'400': _E('Invalid input. `detail` names the field; `error` is invalid_request or unsupported_parameter.'),
               '401': _E('Missing or wrong reader token.'),
               '413': _E('Body empty or larger than 65536 bytes.'),
               '415': _E('Content-Type must be application/json with a Content-Length (no chunked bodies).'),
               '503': _E('knowledge_unavailable: no active knowledge release or it cannot be read (retryable). '
                         'engine_unavailable: the requested engine cannot serve; `reason` says why '
                         '(semantic_dependencies_missing, semantic_model_unavailable, semantic_index_unavailable, '
                         'semantic_index_incompatible, semantic_index_corrupt, semantic_runtime_unavailable) and '
                         '`engine` names it. No other engine is used instead.')}
ENDPOINTS = [
    {'method': 'GET', 'path': '/', 'kind': 'ui', 'summary': 'Local web UI (HTML).', 'auth': False,
     'responses': {'200': {'description': 'HTML page', 'content': {'text/html': {'schema': {'type': 'string'}}}}}},
    {'method': 'GET', 'path': '/health', 'kind': 'health', 'summary': 'Liveness and active release.', 'auth': False,
     'responses': {'200': {'description': 'Active release readable', 'content': {'application/json': {'schema': HEALTH}}},
                   '503': _E('No readable active release.')}},
    {'method': 'GET', 'path': '/stats', 'kind': 'stats', 'summary': 'Enabled document counts of the active release.',
     'auth': False, 'responses': {'200': {'description': 'Counts', 'content': {'application/json': {'schema': STATS}}},
                                  '503': _E('No readable active release.')}},
    {'method': 'GET', 'path': '/engines', 'kind': 'engines', 'auth': False,
     'summary': 'Retrieval engines: default, loaded, available and the reason when not (never loads a model).',
     'responses': {'200': {'description': 'Engine status', 'content': {'application/json': {'schema': ENGINES_RESPONSE}}},
                   '503': _E('No readable active release.')}},
    {'method': 'GET', 'path': '/openapi.json', 'kind': 'openapi', 'summary': 'This document.', 'auth': False,
     'responses': {'200': {'description': 'OpenAPI 3.1 document', 'content': {'application/json': {'schema': {'type': 'object'}}}}}},
    {'method': 'POST', 'path': '/v2/evidence/retrieve', 'kind': 'tool', 'tool': 'search_knowledge', 'auth': True,
     'summary': 'Search (tool search_knowledge).',
     'responses': {'200': {'description': 'Evidence results and a receipt', 'content': {'application/json': {'schema': RETRIEVE_RESPONSE}}}, **POST_ERRORS}},
    {'method': 'POST', 'path': '/v2/evidence/validate', 'kind': 'tool', 'tool': 'validate_evidence', 'auth': True,
     'summary': 'Validate cited documents against a receipt (tool validate_evidence).',
     'responses': {'200': {'description': 'Per-document integrity / availability result', 'content': {'application/json': {'schema': VALIDATE_RESPONSE}}}, **POST_ERRORS}},
    {'method': 'POST', 'path': '/v1/evidence/retrieve', 'kind': 'retired', 'replacement': '/v2/evidence/retrieve',
     'auth': False, 'summary': 'prototype-1 endpoint, retired.', 'deprecated': True,
     'responses': {'410': _E('Retired; `replacement` gives the prototype-2 path. See docs/MIGRATION_prototype-1_to_2.md.')}},
    {'method': 'POST', 'path': '/v1/evidence/validate', 'kind': 'retired', 'replacement': '/v2/evidence/validate',
     'auth': False, 'summary': 'prototype-1 endpoint, retired.', 'deprecated': True,
     'responses': {'410': _E('Retired; `replacement` gives the prototype-2 path. See docs/MIGRATION_prototype-1_to_2.md.')}},
]


def openapi(material_types=None):
    tool_by_name = {t['name']: t for t in tools(material_types)}
    paths = {}
    for ep in ENDPOINTS:
        op = {'summary': ep['summary'], 'operationId': ep.get('tool') or (ep['kind'] + ep['path'].replace('/', '_').replace('.', '_')),
              'responses': dict(ep['responses'])}
        op['responses'].update(COMMON_ERRORS)
        if ep.get('deprecated'):
            op['deprecated'] = True
        if ep.get('tool'):
            tool = tool_by_name[ep['tool']]
            op['description'] = tool['description']
            op['requestBody'] = {'required': True, 'content': {'application/json': {'schema': tool['inputSchema']}}}
        op['security'] = [{'readerToken': []}] if ep['auth'] else []
        paths.setdefault(ep['path'], {})[ep['method'].lower()] = op
    return {'openapi': '3.1.0',
            'info': {'title': 'Basira Knowledge API', 'version': CONTRACT_VERSION,
                     'description': 'Local-first, read-only evidence retrieval with three retrieval engines '
                                    '(lexical, semantic, hybrid). No LLM. Loopback only. Generated from '
                                    'basira/contract.py; the same schemas validate MCP and CLI input. '
                                    f'Server version {__version__}.'},
            'servers': [{'url': 'http://127.0.0.1:8770'}],
            'paths': paths,
            'components': {'securitySchemes': {'readerToken': {
                'type': 'http', 'scheme': 'bearer',
                'description': 'Local reader token from <data>/reader-token.txt (created on first `serve`).'}}}}
