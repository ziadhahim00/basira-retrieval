"""Extensible registry of knowledge types and their metadata schemas.

A new knowledge type is added by registering a TypeSpec. The shared exporter and validator
only talk to the registry, so they need no change when a type is added.
"""
from dataclasses import dataclass, field
from typing import Callable, Optional

from .issues import Issue


@dataclass(frozen=True)
class FieldSpec:
    name: str
    types: tuple                     # accepted Python types for a non-null value
    required: bool = True            # key must be present in metadata
    nullable: bool = False           # None allowed (unknown value)
    description: str = ''
    choices: Optional[tuple] = None


@dataclass(frozen=True)
class TypeSpec:
    type_id: str
    version: str
    description: str
    fields: tuple
    validators: tuple = ()           # callables(document) -> iterable[Issue]
    allow_additional: bool = True    # metadata may carry extra keys (kept under metadata.additional)
    operational: bool = True         # False = documented specification only, no data loaded
    id_prefix: Optional[str] = None
    notes: tuple = ()

    def field_names(self):
        return tuple(f.name for f in self.fields)


class RegistryError(ValueError):
    pass


class TypeRegistry:
    def __init__(self):
        self._types = {}

    def register(self, spec: TypeSpec, replace=False):
        if not isinstance(spec, TypeSpec):
            raise RegistryError('Expected TypeSpec')
        if not spec.type_id or not spec.type_id.replace('_', '').isalnum() or spec.type_id != spec.type_id.lower():
            raise RegistryError(f'Invalid type identifier: {spec.type_id!r}')
        if spec.type_id in self._types and not replace:
            raise RegistryError(f'Type already registered: {spec.type_id}')
        names = spec.field_names()
        if len(set(names)) != len(names):
            raise RegistryError(f'Duplicate field names in {spec.type_id}')
        self._types[spec.type_id] = spec
        return spec

    def get(self, type_id):
        try:
            return self._types[type_id]
        except KeyError:
            raise RegistryError(f'Unregistered material_type: {type_id}') from None

    def __contains__(self, type_id):
        return type_id in self._types

    def type_ids(self):
        return tuple(sorted(self._types))

    def describe(self):
        out = {}
        for tid in self.type_ids():
            s = self._types[tid]
            out[tid] = {'version': s.version, 'description': s.description, 'operational': s.operational,
                        'allow_additional': s.allow_additional, 'id_prefix': s.id_prefix, 'notes': list(s.notes),
                        'fields': [{'name': f.name, 'types': [t.__name__ for t in f.types], 'required': f.required,
                                    'nullable': f.nullable, 'choices': list(f.choices) if f.choices else None,
                                    'description': f.description} for f in s.fields],
                        'validators': [v.__name__ for v in s.validators]}
        return out

    def validate_metadata(self, document):
        """Generic, type-driven checks plus the type's own validators."""
        issues = []
        doc_id = document.get('document_id')
        try:
            spec = self.get(document.get('material_type'))
        except RegistryError as exc:
            return [Issue('error', 'unregistered_type', str(exc), doc_id)]
        meta = document.get('metadata')
        if not isinstance(meta, dict):
            return [Issue('error', 'metadata_not_object', 'metadata must be an object', doc_id)]
        known = set(spec.field_names()) | {'additional'}
        for f in spec.fields:
            if f.name not in meta:
                if f.required:
                    issues.append(Issue('error', 'metadata_missing_field', f'{spec.type_id}.{f.name} missing', doc_id))
                continue
            value = meta[f.name]
            if value is None:
                if not f.nullable:
                    issues.append(Issue('error', 'metadata_null_not_allowed', f'{spec.type_id}.{f.name} is null', doc_id))
                continue
            if not isinstance(value, f.types) or (bool not in f.types and isinstance(value, bool) and int in f.types):
                issues.append(Issue('error', 'metadata_wrong_type',
                                    f'{spec.type_id}.{f.name}: {type(value).__name__}', doc_id))
                continue
            if f.choices and value not in f.choices:
                issues.append(Issue('error', 'metadata_bad_choice', f'{spec.type_id}.{f.name}={value!r}', doc_id))
        extra = set(meta) - known
        if extra:
            issues.append(Issue('error', 'metadata_unknown_keys',
                                f'{spec.type_id}: unexpected keys {sorted(extra)} (use metadata.additional)', doc_id))
        if 'additional' in meta and (not spec.allow_additional or not isinstance(meta['additional'], dict)):
            issues.append(Issue('error', 'metadata_additional_invalid', 'metadata.additional not allowed or not an object', doc_id))
        if not any(i.severity == 'error' for i in issues):
            for validator in spec.validators:
                issues.extend(validator(document))
        return issues
