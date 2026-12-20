"""Basira Sprint 5: experimental dense semantic retrieval (Dense-only, exact search, NumPy).

Independent of the lexical engine: it opens knowledge.db read-only, keeps the vector index in a separate
directory (semantic_indexes/<index_id>/), and is exposed only through an experimental CLI and an evaluation
adapter. No BM25, fusion, reranking or abstention is used here.
"""
__version__ = '0.1.0-sprint5'
