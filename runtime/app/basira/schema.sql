-- knowledge.db, schema basira-knowledge-1. One file per release; never written after activation.
-- Generic tables only: knowledge types are rows in `types`, never separate tables.

CREATE TABLE release_info(
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL                    -- JSON value
);

CREATE TABLE types(
  type_id     TEXT PRIMARY KEY,
  version     TEXT NOT NULL,
  operational INTEGER NOT NULL CHECK(operational IN (0,1)),   -- 1 = searchable through the contract
  origin      TEXT NOT NULL CHECK(origin IN ('builtin','declared')),
  spec        TEXT NOT NULL              -- JSON, TypeRegistry.describe() format
);

CREATE TABLE sources(
  source_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  url       TEXT,
  record    TEXT NOT NULL                -- JSON: full source registry entry (attribution notice, licence...)
);

CREATE TABLE documents(
  doc_rowid       INTEGER PRIMARY KEY,   -- = S0 rowid for migrated documents (keeps E0 tie order); = search_index rowid
  document_id     TEXT NOT NULL UNIQUE,
  material_type   TEXT NOT NULL REFERENCES types(type_id),
  title           TEXT NOT NULL,
  text            TEXT NOT NULL,         -- original text, verbatim
  source_id       TEXT NOT NULL REFERENCES sources(source_id),
  source_key      TEXT,
  reference       TEXT NOT NULL,
  original_url    TEXT,
  language        TEXT NOT NULL,
  text_hash       TEXT NOT NULL,
  content_hash    TEXT NOT NULL,
  metadata        TEXT NOT NULL,         -- JSON, canonical metadata (hadith grades included)
  enabled         INTEGER NOT NULL CHECK(enabled IN (0,1)),
  schema_version  TEXT NOT NULL,
  hash_specs      TEXT NOT NULL,         -- JSON
  identity_method TEXT NOT NULL,
  identity_status TEXT NOT NULL,
  legacy          TEXT,                  -- JSON legacy block (S0 id, rowid, columns, hashes) or NULL
  created_release TEXT NOT NULL,
  updated_release TEXT NOT NULL
);
CREATE INDEX documents_source_key ON documents(source_id, source_key);   -- not unique: S0 has 56 conflicting key groups
CREATE INDEX documents_type ON documents(material_type, enabled);

CREATE TABLE provenance(
  document_id      TEXT NOT NULL REFERENCES documents(document_id),
  input_id         TEXT NOT NULL,
  input_collection TEXT,
  legacy_id        TEXT,
  batch_id         TEXT,                 -- NULL for the S0 migration
  PRIMARY KEY(document_id, input_id)
);

CREATE TABLE identity_map(
  migration_key       TEXT PRIMARY KEY,  -- 's0:<legacy id>' or 'src:<source_id>:<source_key>'
  document_id         TEXT NOT NULL REFERENCES documents(document_id),
  legacy_id           TEXT,
  identity_method     TEXT NOT NULL,
  identity_status     TEXT NOT NULL,
  record              TEXT NOT NULL      -- JSON, identity_map.jsonl line
);
CREATE INDEX identity_map_document ON identity_map(document_id);
CREATE INDEX identity_map_legacy ON identity_map(legacy_id);

-- Projection of documents.metadata.grades (kept in sync on every write; checked by the release validator).
CREATE TABLE hadith_grades(
  grade_id          TEXT PRIMARY KEY,
  document_id       TEXT NOT NULL REFERENCES documents(document_id),
  position          INTEGER NOT NULL,
  entry_method      TEXT NOT NULL CHECK(entry_method IN ('imported','manual')),
  status            TEXT NOT NULL CHECK(status IN ('active','superseded','removed')),
  grade             TEXT,
  original_grade    TEXT,
  upstream_category TEXT,
  scholar           TEXT,
  source            TEXT,
  reference         TEXT,
  recorded_at       TEXT,
  recorded_by       TEXT,
  supersedes        TEXT,
  record            TEXT NOT NULL        -- JSON, the full grade entry
);
CREATE INDEX hadith_grades_document ON hadith_grades(document_id);

-- Derived search fields (see docs/ARCHITECTURE.md §Search index): rowid = documents.doc_rowid,
-- title = search.search_title(title), text = search.search_text(text). Same columns, tokenizer and
-- representations as E0, so bm25(search_index,0,7,1) gives identical scores.
CREATE VIRTUAL TABLE search_index USING fts5(document_id UNINDEXED, title, text, tokenize='unicode61');
