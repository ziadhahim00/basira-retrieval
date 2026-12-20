"""Query processing and search representations.

Every rule here is copied unchanged from the frozen E0 engine (basira_kb/core.py `normalize`
and basira_kb/prototype.py `PrototypeKB.retrieve`) so that E0-unified retrieves exactly what E0
retrieved. Do not "improve" anything in this file: stopwords, expansion, tokenisation and the
AND -> OR fallback are part of the frozen baseline (Sprint 2 forbids retrieval optimisation).
"""
import re
from dataclasses import dataclass
from typing import Optional

STOPWORDS = frozenset({'ما', 'هل', 'كيف', 'عن', 'في', 'من', 'على', 'الى', 'هو', 'هي', 'هذا', 'هذه', 'حكم',
                       'اريد', 'اذكر', 'اعطني', 'يقول', 'قال'})
MAX_TERMS = 20
CANDIDATE_LIMIT = 120          # rows fetched from FTS5 per strategy
CHARACTER_BUDGET = 36000       # sum of len(text) of returned results
BM25_WEIGHTS = (0, 7, 1)       # document_id (unindexed), title, text
_DIACRITICS = re.compile(r'[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]')
_LETTERS = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا', 'ى': 'ي'})
_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩', '0123456789')
_REFERENCE = re.compile(r'(\d{1,3})\s*[:/]\s*(\d{1,3})')


def normalize(value):
    """Search-only transformation (E0 core.normalize). Original texts never pass through it."""
    value = _DIACRITICS.sub('', value)
    return value.translate(_LETTERS).lower()


def search_title(title):
    """Indexed title representation (E0 build_prototype.py)."""
    return normalize(title)


def search_text(text):
    """Indexed text representation (E0 build_prototype.py): normalized text, then a second copy in
    which superscript alef (U+0670) is turned into a full alef before normalization."""
    return normalize(text) + ' ' + normalize(text.replace('\u0670', 'ا'))


@dataclass(frozen=True)
class QueryPlan:
    normalized: str
    terms: tuple
    reference: Optional[tuple]   # (surah, ayah) when the whole query is "s:a" / "s/a"
    all_terms: Optional[str]     # FTS5 expression, terms joined with AND
    any_term: Optional[str]      # FTS5 expression, terms joined with OR

    @property
    def quran_id(self):
        return f'quran:{self.reference[0]}:{self.reference[1]}' if self.reference else None


def plan_query(query):
    normalized = normalize(query).translate(_DIGITS).strip()
    words = list(dict.fromkeys(t for t in re.findall(r'\w+', normalized) if t not in STOPWORDS))[:MAX_TERMS]
    if not words:
        words = list(dict.fromkeys(re.findall(r'\w+', normalized)))[:MAX_TERMS]
    groups = []
    for w in words:
        alternatives = [w]
        if len(w) > 3:
            base = w[2:] if w.startswith('ال') else w
            if len(base) >= 3:
                alternatives.extend([base, 'ال' + base, 'وال' + base, 'فال' + base])
        # Every alternative is quoted: user input can never inject FTS5 operators.
        groups.append('(' + ' OR '.join('"' + x + '"' for x in dict.fromkeys(alternatives)) + ')')
    ref = _REFERENCE.fullmatch(normalized)
    return QueryPlan(normalized=normalized, terms=tuple(words),
                     reference=(int(ref[1]), int(ref[2])) if ref else None,
                     all_terms=' AND '.join(groups) if groups else None,
                     any_term=' OR '.join(groups) if groups else None)
