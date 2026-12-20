"""Deterministic serialization and hash specifications.

Three hashes are kept apart on purpose:
- document_id   : identity (never derived from text alone)
- text_hash     : detects changes of the original text
- content_hash  : detects changes of text or descriptive content/metadata

The legacy prototype-1 content hash is reproduced unchanged so S0 records stay verifiable.
"""
import hashlib
import json

CANONICAL_JSON_OPTIONS = dict(ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

TEXT_HASH_SPEC = 'sha256-utf8-v1'
"""SHA-256 over the UTF-8 bytes of the original text, without any Unicode normalization."""

LEGACY_CONTENT_HASH_SPEC = 'prototype-1-content'
"""SHA-256 over canonical JSON of the 12 prototype-1 item fields (metadata as a parsed object)."""
LEGACY_CONTENT_FIELDS = ('id', 'material_type', 'title', 'source_id', 'source_name', 'origin_url', 'collection',
                         'reference', 'text', 'text_hash', 'metadata', 'review_status')

CONTENT_HASH_SPEC = 'basira-content-v1'
"""SHA-256 over canonical JSON of CONTENT_HASH_FIELDS plus {"hash_spec": CONTENT_HASH_SPEC}.

The text is represented by its text_hash. Excluded on purpose: enabled (operational state),
identity bookkeeping, legacy migration data, schema/hash spec labels and any export-run information.
"""
CONTENT_HASH_FIELDS = ('document_id', 'material_type', 'title', 'text_hash', 'source_id', 'source_key',
                       'reference', 'original_url', 'language', 'metadata')


def canonical_json(value):
    return json.dumps(value, **CANONICAL_JSON_OPTIONS)


def sha256_text(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for block in iter(lambda: fh.read(chunk), b''):
            h.update(block)
    return h.hexdigest()


def text_hash(text):
    return sha256_text(text)


def legacy_content_hash(fields):
    """fields: mapping holding the 12 legacy fields, with metadata as a parsed JSON object."""
    return sha256_text(canonical_json({k: fields[k] for k in LEGACY_CONTENT_FIELDS}))


def content_hash(document):
    body = {k: document[k] for k in CONTENT_HASH_FIELDS}
    body['hash_spec'] = CONTENT_HASH_SPEC
    return sha256_text(canonical_json(body))


def jsonl_line(value):
    return canonical_json(value) + '\n'
