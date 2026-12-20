"""Snapshot Adapter: reads the frozen prototype-1 database (S0) read-only and emits canonical records.

S0 is opened only with `mode=ro&immutable=1` and `PRAGMA query_only=1`. The adapter refuses to run
if SQLite sidecar files exist or if the expected SHA-256 does not match.
"""
import collections
import json
import os
import re
import sqlite3
from pathlib import Path

from ..grading import imported_grade_id, make_grade
from ..hashing import canonical_json, sha256_file
from ..issues import Issue
from .base import SourceAdapter, SourceRecord

SRC_TANZIL, SRC_SUNNAH, SRC_BINBAZ = 'src.tanzil', 'src.sunnah_com', 'src.binbaz'
LEGACY_SOURCE_MAP = {'SRC-TANZIL': SRC_TANZIL, 'SRC-SUNNAH-UPLOADED': SRC_SUNNAH, 'SRC-04': SRC_BINBAZ}
RIWAYAH_PLACEHOLDER_PREFIX = 'تحتاج توثيق'
GRADE_AR_LABEL_ONLY = 'حكم :'
FATWA_QUESTION_PREFIX = 'السؤال:\n'
_ANSWER_LABEL = re.compile(r'\s*الجواب:\s*')
_HADITH_URL = re.compile(r'https://sunnah\.com/([A-Za-z0-9]+):([0-9A-Za-z\-]+)')
_FATWA_URL = re.compile(r'https://binbaz\.org\.sa/fatwas/(\d+)/.*', re.S)
_GRADE_PAREN = re.compile(r'.*\(([^()]+)\)\s*')
LEGACY_COLUMNS = ('material_type', 'title', 'source_id', 'source_name', 'origin_url', 'collection', 'reference',
                  'text_hash', 'review_status', 'enabled', 'revision')


class SnapshotError(RuntimeError):
    pass


class SnapshotS0Adapter(SourceAdapter):
    name = 'snapshot_s0_prototype1'

    def __init__(self, db_path, expected_sha256=None, snapshot_id=None):
        self.path = Path(db_path).resolve()
        self.expected_sha256 = expected_sha256
        self.snapshot_id = snapshot_id
        self.issues = []
        self._fingerprint = None
        self._settings = None

    # -- safety -------------------------------------------------------------------------------
    def _check(self):
        if not self.path.is_file():
            raise SnapshotError(f'Snapshot not found: {self.path}')
        for suffix in ('-wal', '-shm', '-journal'):
            if os.path.exists(str(self.path) + suffix):
                raise SnapshotError(f'Unexpected SQLite sidecar {suffix}; refusing to read')
        digest = sha256_file(self.path)
        if self.expected_sha256 and digest != self.expected_sha256:
            raise SnapshotError(f'Snapshot SHA-256 mismatch: {digest}')
        self._fingerprint = {'path': str(self.path), 'sha256': digest, 'bytes': self.path.stat().st_size,
                             'snapshot_id': self.snapshot_id}

    def _connect(self):
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro&immutable=1', uri=True)
        db.execute('PRAGMA query_only=1')
        db.row_factory = sqlite3.Row
        return db

    def input_fingerprint(self):
        if self._fingerprint is None:
            self._check()
        return self._fingerprint

    # -- sources / context -------------------------------------------------------------------------
    def _load_settings(self):
        if self._settings is None:
            db = self._connect()
            try:
                self._settings = {r['key']: r['value'] for r in db.execute('SELECT key,value FROM settings')}
            finally:
                db.close()
        return self._settings

    def sources(self):
        notice = self._load_settings().get('tanzil_copyright_notice')
        rights = {'owner_assertion': 'Owner states publication of the data is permitted (S1.2 brief, 2026-12-19).',
                  'independent_verification': 'not performed'}
        return [
            {'source_id': SRC_TANZIL, 'legacy_source_ids': ['SRC-TANZIL'], 'name': 'Tanzil Project',
             'url': 'https://tanzil.net', 'material_types': ['quran_text'],
             'edition': 'Tanzil Quran Text (Uthmani, Version 1.1)', 'terms_url': 'https://tanzil.net/docs/Text_License',
             'license_as_stated': 'Creative Commons Attribution 3.0 with verbatim-copy terms (bundled notice)',
             'attribution_notice': notice, 'intermediaries': [], 'rights': rights},
            {'source_id': SRC_SUNNAH, 'legacy_source_ids': ['SRC-SUNNAH-UPLOADED'], 'name': 'Sunnah.com',
             'legacy_source_name': 'Sunnah.com — ملف بيانات مقدم من المستخدم', 'url': 'https://sunnah.com',
             'material_types': ['hadith_text'], 'attribution_notice': None,
             'intermediaries': [{'repository': 'Jaguar16/open-hadith-data',
                                 'url': 'https://github.com/Jaguar16/open-hadith-data', 'commit': None,
                                 'license_as_stated': 'Structured data CC0 1.0; Arabic texts declared public domain by the repository; English translations subject to sunnah.com terms (not imported into Basira)',
                                 'license_read_on': '2026-12-18'}],
             'rights': rights},
            {'source_id': SRC_BINBAZ, 'legacy_source_ids': ['SRC-04'], 'name': 'الموقع الرسمي للشيخ ابن باز',
             'url': 'https://binbaz.org.sa', 'material_types': ['fatwa'], 'attribution_notice': None,
             'intermediaries': [{'repository': 'rn0x/binbaz_database', 'url': 'https://github.com/rn0x/binbaz_database',
                                 'commit': None,
                                 'license_as_stated': 'MIT License for the repository (software license; does not by itself license binbaz.org.sa content)',
                                 'license_read_on': '2026-12-18'}],
             'rights': rights},
        ]

    def context(self):
        db = self._connect()
        try:
            schema = [dict(r) for r in db.execute(
                "SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid")]
            events = [dict(r) for r in db.execute('SELECT id,at,basis,details FROM release_events ORDER BY id')]
            receipts = db.execute('SELECT count(*) FROM receipts').fetchone()[0]
        finally:
            db.close()
        return {'snapshot': self.input_fingerprint(), 'settings': self._load_settings(), 'release_events': events,
                'schema_sql': schema,
                'receipts': {'count_in_snapshot': receipts, 'exported': False,
                             'reason': 'runtime retrieval receipts are not knowledge content'},
                'fts': {'table': 'search_index', 'derived': True,
                        'rebuild_rule': 'title=normalize(title); text=normalize(text)+" "+normalize(text.replace("\\u0670","ا")) using frozen basira_kb.core.normalize'}}

    def finalize(self, record, document_id):
        for g in record.metadata.get('grades', []) if record.material_type == 'hadith_text' else []:
            if g['grade_id'] is None:
                g['grade_id'] = imported_grade_id(document_id, g['original_field'])

    # -- records ---------------------------------------------------------------------------------
    def iter_records(self):
        self.input_fingerprint()
        self.issues = []
        db = self._connect()
        try:
            prov = collections.defaultdict(list)
            for r in db.execute('SELECT item_id,input_id,input_collection FROM provenance ORDER BY rowid'):
                prov[r['item_id']].append({'input_id': r['input_id'], 'input_collection': r['input_collection']})
            seen = set()
            for row in db.execute('SELECT rowid AS legacy_rowid,* FROM items ORDER BY rowid'):
                seen.add(row['id'])
                yield self._record(row, prov.get(row['id'], []))
            # Provenance rows whose item does not exist cannot be attached to any document.
            # They are never dropped silently: each one is reported as a blocking error.
            for item_id in sorted(set(prov) - seen):
                for p in prov[item_id]:
                    self._issue('error', 'orphan_provenance',
                                f'source provenance row references missing item {item_id!r} (input {p["input_id"]})',
                                None)
        finally:
            db.close()

    def _issue(self, severity, code, message, doc=None):
        self.issues.append(Issue(severity, code, message, doc))

    def _record(self, row, provenance):
        raw = row['metadata']
        meta = json.loads(raw)
        legacy = {'legacy_id': row['id'], 'legacy_rowid': row['legacy_rowid'], 'legacy_content_hash': row['content_hash'],
                  'legacy_hash_spec': 'prototype-1-content',
                  'columns': {c: row[c] for c in LEGACY_COLUMNS}, 'metadata': meta,
                  'metadata_raw': None if canonical_json(meta) == raw else raw}
        kind = row['material_type']
        source_id = LEGACY_SOURCE_MAP.get(row['source_id'])
        if source_id is None:
            raise SnapshotError(f'Unknown legacy source {row["source_id"]}')
        common = dict(material_type=kind, title=row['title'], text=row['text'], source_id=source_id,
                      original_url=row['origin_url'] or None, language='ar', enabled=bool(row['enabled']),
                      migration_key=f's0:{row["id"]}', provenance=provenance, legacy=legacy,
                      order_key=(row['legacy_rowid'],))
        builder = {'quran_text': self._quran, 'hadith_text': self._hadith, 'fatwa': self._fatwa}.get(kind)
        if builder is None:
            raise SnapshotError(f'No mapping for material_type {kind}')
        return builder(row, meta, common)

    def _quran(self, row, meta, common):
        s, a = meta['surah'], meta['ayah']
        natural = f'quran:{s}:{a}'
        if natural != row['id']:
            self._issue('error', 'quran_legacy_id_mismatch', f'legacy id {row["id"]} != {natural}', natural)
        riwayah = meta.get('riwayah')
        if isinstance(riwayah, str) and riwayah.startswith(RIWAYAH_PLACEHOLDER_PREFIX):
            self._issue('info', 'quran_riwayah_unknown', 'S0 holds a placeholder saying riwayah needs documentation; exported as null', natural)
            riwayah = None
        mapped = {'surah', 'ayah', 'riwayah', 'edition', 'numbering_scheme'}
        additional = {k: v for k, v in meta.items() if k not in mapped}
        if meta.get('riwayah') is not None and riwayah is None:
            additional['riwayah_as_recorded'] = meta['riwayah']
        additional['review_status'] = row['review_status']
        metadata = {'surah_number': s, 'surah_name': None, 'ayah_number': a, 'riwayah': riwayah,
                    'edition': meta['edition'], 'numbering_scheme': meta['numbering_scheme'], 'additional': additional}
        return SourceRecord(source_key=f'{s}:{a}', natural_document_id=natural, reference=row['reference'],
                            metadata=metadata, **common)

    def _hadith(self, row, meta, common):
        m = _HADITH_URL.fullmatch(row['origin_url'])
        if not m:
            raise SnapshotError(f'Unrecognized hadith URL for {row["id"]}')
        coll, num = m.group(1), m.group(2)
        if coll != meta['collection_id']:
            self._issue('warning', 'hadith_collection_url_mismatch', f'{coll} vs {meta["collection_id"]}', row['id'])
        natural = f'hadith:sunnah.com:{coll}:{num}'
        grades = []
        doc_hint = natural
        if meta.get('grade_en'):
            pm = _GRADE_PAREN.fullmatch(meta['grade_en'])
            grades.append(make_grade(
                grade_id=None, grade=None, original_grade=meta['grade_en'], original_field='grade_en',
                scholar=pm.group(1).strip() if pm else None,
                scholar_basis='parsed_from_parenthetical_in_original_grade' if pm else None,
                reference=None, source=SRC_SUNNAH, entry_method='imported', recorded_at=None, recorded_by=None,
                upstream_category=meta.get('source_grade'),
                notes='upstream_category = source_grade field of the intermediary dataset' if meta.get('source_grade') else None))
        elif meta.get('source_grade'):
            grades.append(make_grade(
                grade_id=None, grade=None, original_grade=None, original_field='source_grade', scholar=None,
                scholar_basis=None, reference=None, source=SRC_SUNNAH, entry_method='imported', recorded_at=None,
                recorded_by=None, upstream_category=meta['source_grade'],
                notes='category from the intermediary dataset without stated grade text or scholar'))
        if meta.get('grade_ar'):
            if meta['grade_ar'].strip() == GRADE_AR_LABEL_ONLY:
                self._issue('info', 'hadith_grade_ar_label_only', 'grade_ar holds only the label "حكم :"; no grade created', doc_hint)
            else:
                grades.append(make_grade(
                    grade_id=None, grade=None, original_grade=meta['grade_ar'], original_field='grade_ar', scholar=None,
                    scholar_basis=None, reference=None, source=SRC_SUNNAH, entry_method='imported', recorded_at=None,
                    recorded_by=None, upstream_category=None, notes=None))
        matn = meta.get('matn_ar')
        if matn == '':
            self._issue('info', 'hadith_matn_empty', 'matn_ar is an empty string in S0; exported as null', doc_hint)
            matn = None
        book = {'id': meta['book_id'], 'id_scheme': 'open-hadith-data book_id (intermediary, not a source numbering)'} \
            if meta.get('book_id') is not None else None
        mapped = {'collection_id', 'collection_ar', 'book_id', 'chapter_number', 'narrator', 'isnad_ar', 'matn_ar',
                  'closing_ar', 'reference', 'grade_en', 'grade_ar', 'source_grade'}
        additional = {k: v for k, v in meta.items() if k not in mapped}
        additional['review_status'] = row['review_status']
        for k in ('grade_en', 'grade_ar', 'source_grade'):
            additional[f'{k}_as_imported'] = meta.get(k)
        metadata = {'collection': coll, 'collection_name_ar': meta.get('collection_ar'), 'book': book,
                    'chapter': meta.get('chapter_number'), 'hadith_number': num, 'narrator': meta.get('narrator'),
                    'isnad': meta.get('isnad_ar'), 'matn': matn, 'matn_is_quotable': False,
                    'closing': meta.get('closing_ar'), 'source_reference': meta.get('reference'),
                    'grades': grades, 'additional': additional}
        return SourceRecord(source_key=f'{coll}:{num}', natural_document_id=natural, reference=row['reference'],
                            metadata=metadata, **common)

    def _fatwa(self, row, meta, common):
        m = _FATWA_URL.fullmatch(row['origin_url'])
        if not m:
            raise SnapshotError(f'Unrecognized fatwa URL for {row["id"]}')
        num = int(m.group(1))
        natural = f'fatwa:binbaz.org.sa:{num}'
        text, q = row['text'], meta['question']
        answer, span, method = None, None, 'not_determined'
        head = FATWA_QUESTION_PREFIX + q
        if text.startswith(head):
            lm = _ANSWER_LABEL.match(text, len(head))
            if lm and lm.end() < len(text) and text.count('الجواب:', len(head)) >= 1:
                span = {'start': lm.end(), 'end': len(text)}
                answer, method = text[span['start']:span['end']], 'literal_label_split_v1'
        if answer is None:
            self._issue('info', 'fatwa_answer_not_determined', 'answer boundary not literally identifiable; answer=null', natural)
        mapped = {'question', 'categories', 'audio'}
        additional = {k: v for k, v in meta.items() if k not in mapped}
        additional['review_status'] = row['review_status']
        additional['legacy_reference_is_file_sequence'] = row['reference']
        metadata = {'scholar': None, 'fatwa_number': num, 'question': q, 'answer': answer, 'answer_span': span,
                    'answer_extraction': method, 'categories': meta.get('categories', []),
                    'publication_date': None, 'audio_url': meta.get('audio'), 'program': row['collection'] or None,
                    'additional': additional}
        return SourceRecord(source_key=str(num), natural_document_id=natural,
                            reference=f'binbaz.org.sa fatwa {num}', metadata=metadata, **common)
