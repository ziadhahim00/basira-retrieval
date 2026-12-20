"""Source adapter contract. An adapter only knows its own source format; identity resolution,
hashing, validation and serialization are shared and live in export.py / validation.py."""
from dataclasses import dataclass, field
from typing import Iterator, Optional


@dataclass
class SourceRecord:
    material_type: str
    title: str
    text: str
    source_id: str
    source_key: Optional[str]              # identity key as known by the source (may be non-unique)
    natural_document_id: Optional[str]     # proposed id; used only if unique in the batch and not already mapped
    reference: str
    original_url: Optional[str]
    language: str
    metadata: dict
    enabled: bool
    migration_key: str                     # internal key linking the record to its input row (not an official id)
    provenance: list = field(default_factory=list)   # [{'input_id':..., 'input_collection':...}]
    legacy: Optional[dict] = None          # verbatim data needed to restore the input record
    identity_note: Optional[str] = None    # why the natural key may be unreliable
    order_key: Optional[tuple] = None      # deterministic output order


class SourceAdapter:
    name = 'abstract'

    def sources(self) -> list:
        """Source registry entries contributed by this adapter."""
        raise NotImplementedError

    def iter_records(self) -> Iterator[SourceRecord]:
        raise NotImplementedError

    def finalize(self, record: SourceRecord, document_id: str) -> None:
        """Hook called once the document_id is known (e.g. to derive ids of nested entries)."""

    def context(self) -> dict:
        """Non-document information needed to restore the input (settings, release events...)."""
        return {}

    def input_fingerprint(self) -> dict:
        return {}
