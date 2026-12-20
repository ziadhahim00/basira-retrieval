"""Declarative knowledge types: register a new type from JSON, without code changes.

The JSON format is the one produced by basira_canonical TypeRegistry.describe():
  {"type_id": "...", "version": "1", "description": "...", "operational": true,
   "allow_additional": true, "id_prefix": "...", "notes": [],
   "fields": [{"name": "...", "types": ["str"], "required": true, "nullable": false,
               "choices": null, "description": ""}]}
Declared types get the generic checks of the registry (fields, types, nullability, choices,
metadata.additional). Type-specific Python validators exist only for the builtin types.
"""
import dataclasses

from basira_canonical.future_types import FUTURE_TYPES
from basira_canonical.registry import FieldSpec, TypeSpec, TypeRegistry

from .errors import ContractError

TYPE_NAMES = {'str': (str,), 'int': (int,), 'float': (float, int), 'bool': (bool,), 'list': (list,), 'dict': (dict,)}


def typespec_from_json(spec):
    if not isinstance(spec, dict):
        raise ContractError('type spec must be a JSON object')
    unknown = set(spec) - {'type_id', 'version', 'description', 'operational', 'allow_additional', 'id_prefix',
                           'notes', 'fields', 'validators'}
    if unknown:
        raise ContractError(f'unknown type spec keys: {sorted(unknown)}')
    if spec.get('validators'):
        raise ContractError('declared types cannot reference Python validators')
    fields = []
    for f in spec.get('fields') or []:
        types = []
        for name in f.get('types') or []:
            if name not in TYPE_NAMES:
                raise ContractError(f'field {f.get("name")!r}: unsupported type {name!r} (use {sorted(TYPE_NAMES)})')
            types.extend(TYPE_NAMES[name])
        if not types:
            raise ContractError(f'field {f.get("name")!r}: types required')
        fields.append(FieldSpec(name=f['name'], types=tuple(dict.fromkeys(types)), required=bool(f.get('required', True)),
                                nullable=bool(f.get('nullable', False)), description=f.get('description') or '',
                                choices=tuple(f['choices']) if f.get('choices') else None))
    for key in ('type_id', 'version', 'description'):
        if not isinstance(spec.get(key), str) or not spec[key]:
            raise ContractError(f'type spec: {key} required')
    ts = TypeSpec(type_id=spec['type_id'], version=spec['version'], description=spec['description'],
                  fields=tuple(fields), allow_additional=bool(spec.get('allow_additional', True)),
                  operational=bool(spec.get('operational', True)), id_prefix=spec.get('id_prefix'),
                  notes=tuple(spec.get('notes') or ()))
    TypeRegistry().register(ts)    # reuse the registry's own identifier / duplicate-field checks
    return ts


def describe(ts):
    reg = TypeRegistry()
    reg.register(ts)
    out = reg.describe()[ts.type_id]
    out['type_id'] = ts.type_id
    out.pop('validators', None)
    return out


def future_type_json(type_id, operational=True):
    """JSON spec of one of the documented future types (research_paper, law, ...)."""
    for ts in FUTURE_TYPES:
        if ts.type_id == type_id:
            return describe(dataclasses.replace(ts, operational=operational))
    raise ContractError(f'unknown future type {type_id!r}; known: {[t.type_id for t in FUTURE_TYPES]}')
