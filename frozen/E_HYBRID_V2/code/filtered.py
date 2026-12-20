"""S8.1: E_LEXICAL_V2 and E_HYBRID_V2 (material-type filtering applied during candidate generation) and the
Sprint 8 closeout E_SEMANTIC_V2 (reference guard in front of the unchanged dense ranking, see
semantic_reference_guard).

Why a new version
  E_LEXICAL_V1 and E_HYBRID_V1 generate candidates over the WHOLE knowledge base (each FTS5 MATCH keeps the best 120
  rows, the semantic side keeps the best 50 documents) and apply a material-type filter only in the final evidence
  stage. A filter on a small material type (quran_text, hadith_text) then often removed every candidate. The V2 engines
  put the same filter INSIDE candidate generation, before ranking:

    lexical  every FTS5 MATCH of the frozen engine gets `AND d.material_type IN (...)`, so the 120-row limit applies to
             rows of the requested types. Strategy D, E4 reference rules, bm25 weights, stopwords and the 120 limit are
             the frozen ones; only the WHERE clause gains the type condition.
    semantic (hybrid only) the frozen SemanticIndex.rank(types=...) mask is applied before the top-50 cut.
    fusion   HY9 (WRRF k=60, 0.6/0.4, depth 50/50, R2, Q2) unchanged.

  Without a filter the V2 classes are NOT used: the product calls the untouched V1 objects, so unfiltered results are
  the frozen ones by construction. The frozen code under P01/frozen is imported, never edited.

Reference / filter conflict
  When the query is an explicit reference (frozen E4 detect()) and a filter is given, the material type of the
  reference is compared with the filter BEFORE any retrieval:
    resolved   -> the target document's material_type
    ambiguous  -> the material types of the candidate documents
    not_found  -> the type implied by the reference kind (quran -> quran_text, hadith -> hadith_text)
  If none of them is in the filter, retrieval stops with strategy `reference_type_mismatch` and no documents: the
  lexical fill is never run, so documents that merely contain the same numbers are not returned. A reference whose
  type IS in the filter follows the frozen path (target first, then filtered lexical fill).

Material types are never hard-coded: any value of documents.material_type can be requested (future types included).
"""
REFERENCE_KIND_TYPE = {'quran': 'quran_text', 'hadith': 'hadith_text'}
ENGINE_IDS_V2 = {'lexical': 'E_LEXICAL_V2', 'hybrid': 'E_HYBRID_V2'}
SEMANTIC_ID_V2 = 'E_SEMANTIC_V2'
FILTER_STAGE = {'v1': 'final_evidence', 'v2': 'candidate_generation'}

_CLASS = None


def reference_types(db, ref, status, target):
    """Material types the detected reference points to (see module doc)."""
    if status == 'resolved':
        row = db.execute('SELECT material_type FROM documents WHERE document_id=?', (target,)).fetchone()
        return {row[0]} if row else set()
    if status == 'ambiguous' and target:
        q = 'SELECT DISTINCT material_type FROM documents WHERE document_id IN (%s)' % ','.join('?' * len(target))
        return {r[0] for r in db.execute(q, list(target))}
    t = REFERENCE_KIND_TYPE.get(ref.get('kind'))
    return {t} if t else set()


def filtered_engine_class():
    """Subclass of the frozen ExperimentalEngine (built lazily, after the frozen code is on sys.path)."""
    global _CLASS
    if _CLASS is not None:
        return _CLASS
    from basira_exp import reference as R
    from basira_exp.engine import ExperimentalEngine

    class FilteredExperimentalEngine(ExperimentalEngine):
        """E_LEXICAL_V2 candidate generation. `types` is set per request by the caller (under the engine lock)."""
        types = None

        def _match(self, expr):
            if not self.types:
                return super()._match(expr)
            score, sp = self._score_sql()
            types = sorted(self.types)
            sql = (f'SELECT d.*,{score} AS rank FROM search_index JOIN documents d '
                   f'ON d.doc_rowid=search_index.rowid WHERE search_index MATCH ? AND d.enabled=1 '
                   f'AND d.material_type IN ({",".join("?" * len(types))}) '
                   f'ORDER BY rank LIMIT {int(self.cfg["candidate_limit"])}')
            return self.db.execute(sql, (*sp, expr, *types)).fetchall()

        def type_conflict(self, query):
            """None, or the info dict of a reference whose material type is outside the filter."""
            if not self.types or self.cfg['reference'] != 'e4':
                return None
            ref = R.detect(query, self.collections)
            if not ref:
                return None
            status, target = R.resolve(self.db, ref)
            rtypes = reference_types(self.db, ref, status, target)
            if rtypes & set(self.types):
                return None
            return {'reference': ref, 'reference_resolution': status,
                    'reference_material_types': sorted(rtypes), 'requested_material_types': sorted(self.types)}

        def candidates(self, query):
            conflict = self.type_conflict(query)
            if conflict is not None:
                return 'reference_type_mismatch', [], conflict
            return super().candidates(query)

    _CLASS = FilteredExperimentalEngine
    return _CLASS


def semantic_reference_guard(db, collections, query, types):
    """E_SEMANTIC_V2 (Sprint 8 closeout): reference handling in front of the unchanged E_SEMANTIC_V1 ranking.

    Uses the frozen E4 rules (detect / resolve) exactly as the lexical engine does. Returns None when the query is not
    an explicit reference: the caller then runs E_SEMANTIC_V1 unchanged. Otherwise returns a decision dict:
      status 'type_mismatch' -> no documents (reference type outside the filter)
      status 'not_found'     -> no documents
      status 'ambiguous'     -> no documents, candidates listed
      status 'resolved'      -> the target document only (method exact_reference); the dense model is not called,
                                because a bare reference has no meaning for an embedding model.
    Never substitutes other documents."""
    from basira_exp import reference as R
    ref = R.detect(query, collections)
    if not ref:
        return None
    status, target = R.resolve(db, ref)
    out = {'reference': ref, 'reference_resolution': status, 'target': target if status == 'resolved' else None,
           'candidates': target if status == 'ambiguous' else None}
    if types:
        rtypes = reference_types(db, ref, status, target)
        if not rtypes & set(types):
            return dict(out, status='type_mismatch', reference_material_types=sorted(rtypes),
                        requested_material_types=sorted(types))
    return dict(out, status=status)


class TypedSemantic:
    """Semantic side of E_HYBRID_V2: the frozen adapter's encode/rank, with the type mask applied before top-depth."""

    def __init__(self, base):
        self.base = base
        self.types = None
        self.index = base.index
        self.index_id = base.index_id
        self.cold_start = getattr(base, 'cold_start', {})

    def encode(self, query, timings=None):
        return self.base.encode(query, timings)

    def rank(self, qv, depth, timings=None):
        res = self.base.index.rank(qv, k=depth, types=self.types or None, timings=timings)
        return [{'document_id': r['document_id'], 'rank': i, 'score': r['score'], 'material_type': r['material_type'],
                 'best_chunk': r['best_chunk'], 'best_chunk_index': r['best_chunk_index'], 'n_chunks': r['n_chunks']}
                for i, r in enumerate(res, 1)]
