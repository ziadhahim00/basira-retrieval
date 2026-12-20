"""Validation issue record. Severity: error (blocks the export), warning, info."""
from dataclasses import dataclass, asdict
from typing import Optional

SEVERITIES = ('error', 'warning', 'info')


@dataclass(frozen=True)
class Issue:
    severity: str
    code: str
    message: str
    document_id: Optional[str] = None

    def as_dict(self):
        return asdict(self)
