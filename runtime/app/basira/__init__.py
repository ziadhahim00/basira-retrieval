"""Basira unified knowledge engine (Sprint 8, contract prototype-3; Sprint 2 base, prototype-2).

Layers (logical, one Python package):
  data management : ingest.py, releases.py, grades.py, typespecs.py (+ basira_canonical: adapters,
                    type registry, validation, identity, hashing)
  knowledge store : knowledge.py + schema.sql (SQLite knowledge.db, read-only at query time)
  retrieval       : engines.py (the three frozen engines: lexical, semantic, hybrid) + engine.py
                    (release pinning, result records, receipts, evidence validation); search.py = E0 helpers
  runtime storage : runtime.py (SQLite runtime.db, receipts only)
  interfaces      : contract.py (single source of tool schemas/validation/OpenAPI), http.py, mcp.py, cli.py
"""
__version__ = '3.0.0'
CONTRACT_VERSION = 'prototype-3'
