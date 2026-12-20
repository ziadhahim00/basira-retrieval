"""Operational knowledge types present in S0: quran_text, hadith_text, fatwa."""
from .grading import validate_grades
from .issues import Issue
from .registry import FieldSpec as F, TypeSpec, TypeRegistry

S, I, L, D = (str,), (int,), (list,), (dict,)


def _quran_identity(doc):
    m = doc['metadata']
    if not 1 <= m['surah_number'] <= 114 or m['ayah_number'] < 1:
        yield Issue('error', 'quran_bad_reference', 'surah/ayah out of range', doc['document_id'])
    if doc['document_id'] != f"quran:{m['surah_number']}:{m['ayah_number']}":
        yield Issue('error', 'quran_id_mismatch', 'document_id must be quran:<surah>:<ayah>', doc['document_id'])


def _hadith_rules(doc):
    m = doc['metadata']
    if m['matn_is_quotable'] is not False:
        yield Issue('error', 'hadith_matn_quotable', 'matn is derived and must not replace the original text', doc['document_id'])
    yield from validate_grades(doc['document_id'], m['grades'])


def _fatwa_rules(doc):
    m, text = doc['metadata'], doc['text']
    if m['question'] not in text:
        yield Issue('error', 'fatwa_question_not_in_text', 'question must be part of the full original text', doc['document_id'])
    if m['answer'] is not None:
        span = m['answer_span']
        if not (isinstance(span, dict) and isinstance(span.get('start'), int) and isinstance(span.get('end'), int)
                and text[span['start']:span['end']] == m['answer']):
            yield Issue('error', 'fatwa_answer_not_literal', 'answer must be a literal slice of text', doc['document_id'])
    elif m['answer_span'] is not None:
        yield Issue('error', 'fatwa_answer_span_without_answer', 'answer_span set while answer is null', doc['document_id'])


QURAN = TypeSpec('quran_text', '1', 'One complete Quran verse (ayah) as published by the registered edition.', (
    F('surah_number', I), F('surah_name', S, nullable=True, description='null: not present in the source data'),
    F('ayah_number', I),
    F('riwayah', S, nullable=True, description='null when the source does not state it'),
    F('edition', S), F('numbering_scheme', S),
), validators=(_quran_identity,), id_prefix='quran')

HADITH = TypeSpec('hadith_text', '1', 'One complete hadith record (isnad + matn) as published by the source.', (
    F('collection', S), F('collection_name_ar', S, nullable=True),
    F('book', D, nullable=True, description='{"id": <value>, "id_scheme": <who assigned it>}'),
    F('chapter', S + I, nullable=True), F('hadith_number', S, description='number as written in the source reference/URL'),
    F('narrator', S, nullable=True), F('isnad', S, nullable=True),
    F('matn', S, nullable=True, description='derived field from the source; NOT a quotation of the original text'),
    F('matn_is_quotable', (bool,)),
    F('closing', S, nullable=True), F('source_reference', S, nullable=True),
    F('grades', L, description='list of grade entries; empty = no grade recorded (not weak)'),
), validators=(_hadith_rules,), id_prefix='hadith')

FATWA = TypeSpec('fatwa', '1', 'One complete fatwa: question and answer kept together.', (
    F('scholar', S, nullable=True), F('fatwa_number', I),
    F('question', S), F('answer', S, nullable=True, description='literal slice of text, or null if not determinable'),
    F('answer_span', D, nullable=True), F('answer_extraction', S),
    F('categories', L), F('publication_date', S, nullable=True), F('audio_url', S, nullable=True),
    F('program', S, nullable=True),
), validators=(_fatwa_rules,), id_prefix='fatwa')

BUILTIN_TYPES = (QURAN, HADITH, FATWA)


def default_registry():
    reg = TypeRegistry()
    for spec in BUILTIN_TYPES:
        reg.register(spec)
    return reg
