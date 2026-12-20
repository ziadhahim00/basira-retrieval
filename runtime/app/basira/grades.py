"""Owner administration of manual hadith grades (local CLI only; no HTTP or MCP route can reach it).

Every change goes through the ingestion pipeline as a one-record batch and produces a new
validated release: text, text_hash and document_id never change; metadata (and therefore
content_hash) does. Imported grades are immutable. Scholarly disagreement is never resolved:
all active grades are kept and shown side by side.
"""
import json
import re
import uuid
from contextlib import closing

from basira_canonical.grading import GradeError, add_manual_grade, correct_manual_grade, remove_manual_grade

from . import knowledge as K
from .engine import Engine
from .errors import ContractError
from .ingest import run_lines

_LABEL_ONLY = re.compile(r'^\s*حكم\s*[:：]?\s*$')


def _pinned(store):
    return closing(K.connect_readonly(store.db_path(store.active_id())))


def _hadith(db, document_id):
    row = db.execute('SELECT * FROM documents WHERE document_id=?', (document_id,)).fetchone()
    if row is None:
        row = db.execute('SELECT d.* FROM identity_map m JOIN documents d USING(document_id) WHERE m.legacy_id=?',
                         (document_id,)).fetchone()
    if row is None:
        raise ContractError(f'unknown document {document_id!r}')
    if row['material_type'] != 'hadith_text':
        raise ContractError(f'{row["document_id"]} is {row["material_type"]}, not hadith_text')
    return row


def _summary(row, all_grades=False):
    meta = json.loads(row['metadata'])
    grades = meta.get('grades') or []
    if not all_grades:
        grades = [g for g in grades if g['status'] == 'active']
    return {'document_id': row['document_id'], 'reference': row['reference'], 'title': row['title'],
            'enabled': bool(row['enabled']), 'text_excerpt': row['text'][:160],
            'grades': grades, 'grade_status': 'recorded' if grades else 'no_grade_recorded'}


def show(store, document_id, all_grades=True):
    with _pinned(store) as db:
        return _summary(_hadith(db, document_id), all_grades)


def search(engine, text, limit=10):
    """Find hadith by id, legacy id, reference or text (E0 search core, no receipt written)."""
    with _pinned(engine.store) as db:
        rows = db.execute('SELECT d.* FROM documents d WHERE d.material_type=? AND (d.document_id=? OR d.reference=? '
                          'OR d.document_id IN (SELECT document_id FROM identity_map WHERE legacy_id=?)) LIMIT ?',
                          ('hadith_text', text, text, text, limit)).fetchall()
        if not rows:
            _, selected = engine.search_rows(db, text, limit, ['hadith_text'])
            rows = [r for r, _ in selected]
        return [_summary(r, all_grades=False) for r in rows]


LOCK_WAIT = 60.0   # seconds a grade command waits for a concurrent update instead of failing


def _commit(store, document_id, compute, op, grade_id, activate, fault):
    """Read the hadith and derive its new grade list under the update lock (via build_lines), so two
    concurrent grade commands are serialised and neither can overwrite the other's change."""
    def build_lines(db):
        row = _hadith(db, document_id)
        try:
            grades = compute(json.loads(row['metadata'])['grades'])
        except GradeError as exc:
            raise ContractError(str(exc)) from None
        meta = dict(json.loads(row['metadata']), grades=grades)
        return [(1, {'document_id': row['document_id'], 'metadata': meta,
                     'provenance': {'input_id': f'grade-admin:{op}:{grade_id}', 'input_collection': 'manual_grade_admin'}})]
    result = run_lines(store, None, batch_name='manual_grade_admin', kind=f'grade_{op}', activate=activate,
                       fault=fault, preserve_manual_grades=False, build_lines=build_lines, lock_wait=LOCK_WAIT)
    ops = result['summary']['operations']
    if ops['UPDATE'] != 1:
        raise ContractError(f'grade change not applied: {result["summary"]["reasons"]}')
    result['grade_id'] = grade_id
    return result


def _check_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f'{label} is required')
    if label == 'grade' and _LABEL_ONLY.match(value):
        raise ContractError('«حكم :» is a label, not a grade')
    return value.strip()


def add(store, document_id, *, grade, scholar, source, reference, recorded_by, notes=None, activate=True, fault=None):
    """grade: the grade text exactly as written by the scholar/source (stored as original_grade;
    normalisation into `grade` is deferred by owner decision 3)."""
    values = {'original_grade': _check_text(grade, 'grade'), 'scholar': _check_text(scholar, 'scholar'),
              'source': _check_text(source, 'source'), 'reference': _check_text(reference, 'reference'),
              'recorded_by': _check_text(recorded_by, 'recorded_by')}
    with _pinned(store) as db:
        document_id = _hadith(db, document_id)['document_id']     # fail fast on unknown / non-hadith ids
    grade_id, at = f'grade:manual:{uuid.uuid4()}', K.utc_now()
    return _commit(store, document_id, lambda old: add_manual_grade(
        old, grade=None, recorded_at=at, notes=notes, grade_id=grade_id, **values), 'add', grade_id, activate, fault)


def _document_of_grade(store, grade_id):
    with _pinned(store) as db:
        hit = db.execute('SELECT document_id FROM hadith_grades WHERE grade_id=?', (grade_id,)).fetchone()
    if not hit:
        raise ContractError(f'unknown grade_id {grade_id!r}')
    return hit[0]


def edit(store, grade_id, *, recorded_by, activate=True, fault=None, **changes):
    changes = {k: v for k, v in changes.items() if v is not None}
    if 'grade' in changes:
        changes['original_grade'] = _check_text(changes.pop('grade'), 'grade')
    if not changes:
        raise ContractError('nothing to change')
    by, at = _check_text(recorded_by, 'recorded_by'), K.utc_now()
    new_id = f'grade:manual:{uuid.uuid4()}'

    def compute(old):
        out = correct_manual_grade(old, grade_id, recorded_by=by, recorded_at=at, **changes)
        out[-1]['grade_id'] = new_id          # fixed id: identical in preview and under the lock
        return out
    return _commit(store, _document_of_grade(store, grade_id), compute, 'edit', new_id, activate, fault)


def remove(store, grade_id, *, recorded_by, activate=True, fault=None):
    by, at = _check_text(recorded_by, 'recorded_by'), K.utc_now()
    return _commit(store, _document_of_grade(store, grade_id),
                   lambda old: remove_manual_grade(old, grade_id, recorded_by=by, recorded_at=at),
                   'remove', grade_id, activate, fault)


def engine_for(store):
    return Engine(store.root)
