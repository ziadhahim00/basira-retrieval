"""E4 (H07): Arabic reference recognition for the experimental engine. Rules, not guesses:

* Quran: "49:13" / "49/13" (Arabic-Indic digits too), "سورة <name> [آية|الآية|اية] <n>", "<name> <n>" ONLY when the
  whole query is the name and the number, "الآية <ordinal|n> من سورة <name>". Names come from surahs.py.
* Hadith: "<collection name> [رقم|حديث رقم] <n>" ONLY when the whole query is that. Collection names are read from the
  release (metadata.collection_name_ar) plus a few unambiguous short forms.
* A detected reference is RESOLVED only if exactly one enabled document has that identifier. Muslim-style numbers that
  exist only with letter suffixes (2244a, 2244b) are AMBIGUOUS and are not resolved.
* A question that merely contains a number is never treated as a reference (the patterns must match the whole query).

detect(query) -> None | {'kind', 'raw', 'surah'/'collection', 'number'(s)}
resolve(db, ref) -> ('resolved', document_id) | ('not_found', None) | ('ambiguous', [ids])
"""
import json
import re

from basira.search import normalize

from .surahs import ALIASES, NAMES

_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
ORDINALS = {'الاولي': 1, 'الثانيه': 2, 'الثالثه': 3, 'الرابعه': 4, 'الخامسه': 5, 'السادسه': 6, 'السابعه': 7,
            'الثامنه': 8, 'التاسعه': 9, 'العاشره': 10}
HADITH_SHORT = {'البخاري': 'bukhari', 'الترمذي': 'tirmidhi', 'النسائي': 'nasai', 'ابن ماجه': 'ibnmajah',
                'ابي داود': 'abudawud', 'ابو داود': 'abudawud', 'الدارمي': 'darimi'}


def _n(s):
    """Comparison form: E0 normalize + ta marbuta -> ha + digits -> ASCII + single spaces."""
    s = normalize(s).translate(_DIGITS).replace('ة', 'ه')
    return re.sub(r'\s+', ' ', s).strip()


_SURAH = {}
for num, name in NAMES.items():
    _SURAH[_n(name)] = num
for name, num in ALIASES.items():
    _SURAH.setdefault(_n(name), num)
_SURAH_ALT = '|'.join(sorted((re.escape(k) for k in _SURAH), key=len, reverse=True))
_AYAH = r'(?:ايه|الايه|ايات|الايات|اية|الاية)'
_ORD = '|'.join(ORDINALS)

P_NUMERIC = re.compile(r'(\d{1,3})\s*[:/]\s*(\d{1,3})')
P_SURAH_AYAH = re.compile(rf'(?:سوره )({_SURAH_ALT})(?: (?:{_AYAH}|رقم))? (\d{{1,3}})')
P_NAME_NUM = re.compile(rf'({_SURAH_ALT}) (\d{{1,3}})')
P_ORDINAL = re.compile(rf'(?:{_AYAH}) (?:(?:رقم )?(\d{{1,3}})|({_ORD})) من سوره ({_SURAH_ALT})')


class Collections:
    """Hadith collection names read from the release (data-driven) + unambiguous short forms."""

    def __init__(self, db):
        names = {}
        for meta, in db.execute("SELECT DISTINCT json_extract(metadata,'$.collection_name_ar') || '|' || "
                                "json_extract(metadata,'$.collection') FROM documents WHERE material_type='hadith_text'"):
            if meta and '|' in meta:
                ar, slug = meta.split('|', 1)
                names[_n(ar)] = slug
        for k, v in HADITH_SHORT.items():
            names.setdefault(_n(k), v)
        self.names = names
        alt = '|'.join(sorted((re.escape(k) for k in names), key=len, reverse=True))
        self.pattern = re.compile(rf'({alt}) (?:(?:حديث )?رقم )?(\d{{1,5}})')


def detect(query, collections=None):
    q = _n(query)
    m = P_NUMERIC.fullmatch(q)
    if m:
        return {'kind': 'quran', 'form': 'numeric', 'surah': int(m[1]), 'ayah': int(m[2])}
    m = P_SURAH_AYAH.fullmatch(q)
    if m:
        return {'kind': 'quran', 'form': 'surah_name_ayah', 'surah': _SURAH[m[1]], 'ayah': int(m[2])}
    m = P_ORDINAL.fullmatch(q)
    if m:
        ayah = int(m[1]) if m[1] else ORDINALS[m[2]]
        return {'kind': 'quran', 'form': 'ordinal', 'surah': _SURAH[m[3]], 'ayah': ayah}
    m = P_NAME_NUM.fullmatch(q)
    if m:
        return {'kind': 'quran', 'form': 'name_number', 'surah': _SURAH[m[1]], 'ayah': int(m[2])}
    if collections is not None:
        m = collections.pattern.fullmatch(q)
        if m:
            return {'kind': 'hadith', 'form': 'collection_number', 'collection': collections.names[m[1]],
                    'number': m[2]}
    return None


def resolve(db, ref):
    if ref['kind'] == 'quran':
        did = f"quran:{ref['surah']}:{ref['ayah']}"
        row = db.execute('SELECT 1 FROM documents WHERE document_id=? AND enabled=1', (did,)).fetchone()
        return ('resolved', did) if row else ('not_found', None)
    base = f"hadith:sunnah.com:{ref['collection']}:{ref['number']}"
    if db.execute('SELECT 1 FROM documents WHERE document_id=? AND enabled=1', (base,)).fetchone():
        return 'resolved', base
    variants = [r[0] for r in db.execute("SELECT document_id FROM documents WHERE enabled=1 AND document_id GLOB ?",
                                         (base + '[a-z]',))]
    if variants:
        return 'ambiguous', sorted(variants)
    return 'not_found', None


def describe():
    return {'surah_names': len(NAMES), 'aliases': len(ALIASES), 'ordinals': list(ORDINALS),
            'patterns': {'numeric': P_NUMERIC.pattern, 'surah_ayah': 'سوره <name> [ايه|رقم] <n>',
                         'ordinal': 'الايه <ordinal|n> من سوره <name>', 'name_number': '<name> <n> (whole query)',
                         'hadith': '<collection> [حديث] [رقم] <n> (whole query)'}}


def to_json(ref):
    return json.dumps(ref, ensure_ascii=False, sort_keys=True)
