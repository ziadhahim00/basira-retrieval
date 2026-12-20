"""Specifications for future knowledge types. Documented only: NOT registered by default,
no adapters, no data. Register one with `registry.register(spec)` once a real source exists.

Evidence locators (page/section) for document-like types are specified here so that a later
chunking stage can point back to the exact place in the original document.
"""
from .registry import FieldSpec as F, TypeSpec

S, I, L, D = (str,), (int,), (list,), (dict,)

EVIDENCE_LOCATOR_SPEC = {
    'description': 'Points a retrieved passage back to its original document; stored on derived chunks, not on documents.',
    'fields': {'document_id': 'parent document', 'page_start': 'int|null', 'page_end': 'int|null',
               'section_path': 'list[str]|null (e.g. ["3", "3.2"])', 'char_start': 'int offset in document text',
               'char_end': 'int', 'locator_source': 'how the page/section was determined (pdf_layout, manual, ...)'},
}

_DOC_COMMON = (
    F('organization', S, nullable=True), F('authors', L), F('publication_date', S, nullable=True),
    F('document_type', S), F('doi', S, nullable=True), F('page_count', I, nullable=True),
    F('topics', L), F('edition', S, nullable=True), F('original_file_sha256', S, nullable=True),
    F('extraction_method', S, nullable=True, description='e.g. pdf_text, ocr, ai_assisted; required for auditing'),
)

_LEGAL_COMMON = (
    F('issuer', S), F('instrument_number', S, nullable=True), F('jurisdiction', S),
    F('unit_key', S, description='article/clause identifier inside the instrument'),
    F('effective_from', S, nullable=True), F('effective_to', S, nullable=True),
    F('legal_status', S, choices=('unknown', 'pending', 'in_force', 'repealed')),
    F('publication_date', S, nullable=True), F('official_gazette_reference', S, nullable=True),
)

RESEARCH_PAPER = TypeSpec('research_paper', '0-draft', 'Academic or research paper.', _DOC_COMMON,
                          operational=False, id_prefix='paper', notes=('identity: DOI when present, else UUID mapping',))
INSTITUTIONAL_REPORT = TypeSpec('institutional_report', '0-draft', 'Report by an institution (e.g. UN agencies, NGOs).',
                                _DOC_COMMON, operational=False, id_prefix='report',
                                notes=('identity: organization + report code/year when stable, else UUID mapping',))
LAW = TypeSpec('law', '0-draft', 'One unit (article) of a law.', _LEGAL_COMMON, operational=False, id_prefix='law')
REGULATION = TypeSpec('regulation', '0-draft', 'One unit of a regulation.', _LEGAL_COMMON, operational=False,
                      id_prefix='regulation')
GOVERNMENT_DECISION = TypeSpec('government_decision', '0-draft', 'Government decision or decree.', _LEGAL_COMMON,
                               operational=False, id_prefix='decision')
OFFICIAL_GUIDELINE = TypeSpec('official_guideline', '0-draft', 'Official guideline or circular.', (
    F('issuer', S), F('guideline_number', S, nullable=True), F('jurisdiction', S, nullable=True),
    F('publication_date', S, nullable=True), F('effective_from', S, nullable=True), F('topics', L),
), operational=False, id_prefix='guideline')

FUTURE_TYPES = (RESEARCH_PAPER, INSTITUTIONAL_REPORT, LAW, REGULATION, GOVERNMENT_DECISION, OFFICIAL_GUIDELINE)
