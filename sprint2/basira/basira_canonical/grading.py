"""Hadith grading data model: multiple documented grades per hadith.

Rules enforced here:
- Imported grades are preserved verbatim and can never be edited or removed through this module.
- Manual (owner-added) grades can be added, corrected (new entry superseding the old) and removed
  (status flag; the entry is kept for audit).
- No field is invented: unknown scholar/reference/date stay None.
- A missing grade means "no grade recorded", never "weak".
- Grade changes touch metadata only; document_id and text never change.
"""
import uuid

from .issues import Issue

ENTRY_METHODS = ('imported', 'manual')
STATUSES = ('active', 'superseded', 'removed')
GRADE_FIELDS = ('grade_id', 'grade', 'original_grade', 'original_field', 'scholar', 'scholar_basis', 'reference',
                'source', 'entry_method', 'recorded_at', 'recorded_by', 'status', 'supersedes',
                'upstream_category', 'notes')


class GradeError(ValueError):
    pass


def make_grade(**values):
    unknown = set(values) - set(GRADE_FIELDS)
    if unknown:
        raise GradeError(f'Unknown grade fields: {sorted(unknown)}')
    entry = {k: None for k in GRADE_FIELDS}
    entry.update(values)
    if entry['status'] is None:
        entry['status'] = 'active'
    return entry


def imported_grade_id(document_id, original_field):
    """Deterministic: the same imported field of the same document always gets the same id."""
    return f'{document_id}#grade:imported:{original_field}'


def add_manual_grade(grades, *, grade, original_grade, scholar, reference, source, recorded_by, recorded_at,
                     notes=None, grade_id=None):
    if not recorded_by or not recorded_at:
        raise GradeError('Manual grades require recorded_by and recorded_at')
    if not (original_grade or grade):
        raise GradeError('A manual grade needs grade or original_grade')
    entry = make_grade(grade_id=grade_id or f'grade:manual:{uuid.uuid4()}', grade=grade, original_grade=original_grade,
                       original_field=None, scholar=scholar, scholar_basis='entered_by_owner' if scholar else None,
                       reference=reference, source=source, entry_method='manual', recorded_at=recorded_at,
                       recorded_by=recorded_by, notes=notes)
    if any(g['grade_id'] == entry['grade_id'] for g in grades):
        raise GradeError('Duplicate grade_id')
    return list(grades) + [entry]


def _find_manual(grades, grade_id):
    for i, g in enumerate(grades):
        if g['grade_id'] == grade_id:
            if g['entry_method'] != 'manual':
                raise GradeError('Imported grades are immutable')
            if g['status'] != 'active':
                raise GradeError('Only active manual grades can change')
            return i
    raise GradeError('Unknown grade_id')


def correct_manual_grade(grades, grade_id, *, recorded_by, recorded_at, **changes):
    i = _find_manual(grades, grade_id)
    old = grades[i]
    allowed = {'grade', 'original_grade', 'scholar', 'reference', 'source', 'notes'}
    if set(changes) - allowed:
        raise GradeError(f'Cannot change {sorted(set(changes) - allowed)}')
    out = [dict(g) for g in grades]
    out[i]['status'] = 'superseded'
    values = {k: old[k] for k in allowed}
    values.update(changes)
    out = add_manual_grade(out, recorded_by=recorded_by, recorded_at=recorded_at, **values)
    out[-1]['supersedes'] = grade_id
    return out


def remove_manual_grade(grades, grade_id, *, recorded_by, recorded_at):
    i = _find_manual(grades, grade_id)
    out = [dict(g) for g in grades]
    note = f'removed by {recorded_by} at {recorded_at}'
    out[i]['status'] = 'removed'
    out[i]['notes'] = (out[i]['notes'] + '; ' if out[i]['notes'] else '') + note
    return out


def validate_grades(document_id, grades):
    issues = []
    if not isinstance(grades, list):
        return [Issue('error', 'grades_not_list', 'metadata.grades must be a list', document_id)]
    seen = set()
    for g in grades:
        if not isinstance(g, dict) or set(g) != set(GRADE_FIELDS):
            issues.append(Issue('error', 'grade_bad_shape', 'grade entry fields mismatch', document_id))
            continue
        if g['grade_id'] in seen or not isinstance(g['grade_id'], str):
            issues.append(Issue('error', 'grade_bad_id', f'duplicate or invalid grade_id {g["grade_id"]!r}', document_id))
        seen.add(g['grade_id'])
        if g['entry_method'] not in ENTRY_METHODS:
            issues.append(Issue('error', 'grade_bad_method', str(g['entry_method']), document_id))
        if g['status'] not in STATUSES:
            issues.append(Issue('error', 'grade_bad_status', str(g['status']), document_id))
        if g['entry_method'] == 'manual' and not (g['recorded_by'] and g['recorded_at']):
            issues.append(Issue('error', 'grade_manual_unrecorded', 'manual grade without recorded_by/at', document_id))
        if not (g['grade'] or g['original_grade'] or g['upstream_category']):
            issues.append(Issue('error', 'grade_empty', 'grade entry without any grade value', document_id))
    return issues
