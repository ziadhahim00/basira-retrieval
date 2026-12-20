# Basira Canonical Data Model — Specification

- Document schema version: `basira-canonical-1`
- Export schema version: `basira-export-1`
- Phase: P01 / S1.2. Status: **Approved** by the project owner on 2026-12-19 (see §11 and `P01/P01_S1_2_CLOSEOUT.md`).
- Reference implementation: `P01/s1_2/code/basira_canonical/` (Python stdlib only).
- Applies to: Basira — Extensible Knowledge Base & Evidence Retrieval Engine for RAG Applications.

This document is the normative description of the canonical record. The handover report
(`P01/P01_S1_2_HANDOVER.md`) describes how the S0 snapshot was migrated into it and what was found.

---

## 1. Principles

1. **Originals are separate from derivatives.** A canonical document holds the original text and
   metadata. Search-index rows (FTS5 text produced by `normalize()`) are derived data, and they are
   rebuilt from the canonical files. They are never stored as part of the document.
2. **No change to original text.** `text` is stored byte for byte as received. No Unicode
   normalization (NFC/NFD/NFKC), no whitespace trimming, no diacritic removal.
3. **Nothing invented, nothing dropped.** Unknown optional values are `null`. Every source field
   that has no canonical slot is kept under `metadata.additional`. Every legacy column is kept
   under `legacy`.
4. **`material_type` is not `source_id`.** The type says what the item *is* (Quran verse,
   hadith, fatwa, research paper…). The source says *where it came from*. One source can supply
   several types, and one type can come from many sources.
5. **Identity is not content.** `document_id` stays the same when text or metadata change.
   `text_hash` is never used as identity, and two records are never merged because their text
   matches.
6. **Deterministic serialization.** Given the same input and the same identity map, the
   exporter writes byte-identical data files.

## 2. Canonical document (one JSON object per line in `documents.jsonl`)

### 2.1 Core fields (approved list)

| Field | Type | Required | Meaning |
|---|---|---|---|
| `document_id` | string | yes | Stable identity (see §4). Never reused for another item. |
| `material_type` | string | yes | Registered type id (see §3). |
| `title` | string | yes | Display title as received. |
| `text` | string | yes, non-empty | The full original text, unmodified. This is the text to quote. |
| `source_id` | string | yes | Id of an entry in `sources.json` (`src.*`). |
| `source_key` | string | yes | The item's key *inside* its source (e.g. `2:255`, `bukhari:1`, `2746`). |
| `reference` | string | yes | Human-readable citation. |
| `original_url` | string or null | yes (nullable) | Link to the item at its source. |
| `language` | string | yes | BCP-47 code (`ar`). |
| `text_hash` | string | yes | See §5. |
| `content_hash` | string | yes | See §5. |
| `metadata` | object | yes | Type-specific metadata, validated by the registry (§3, §6). |
| `enabled` | boolean | yes | Whether the item is served at runtime. Not part of `content_hash`. |

### 2.2 Technical / migration fields (kept apart from the core)

| Field | Meaning |
|---|---|
| `schema_version` | `basira-canonical-1`. |
| `hash_specs` | `{"text_hash": "sha256-utf8-v1", "content_hash": "basira-content-v1"}`. |
| `identity` | `{"method": "natural_key" \| "uuid_fallback", "status": "confirmed" \| "needs_owner_decision"}`. |
| `legacy` | Everything needed to restore the original row exactly: `legacy_id`, `legacy_rowid`, `legacy_content_hash`, `legacy_hash_spec` (`prototype-1-content`), `columns` (the 11 other legacy columns: title, source_id, source_name, origin_url, collection, reference, text_hash, review_status, material_type, enabled, revision), `metadata` (the parsed legacy metadata object), `metadata_raw` (the legacy JSON string when it is not byte-equal to the canonical re-serialization; `null` otherwise — it is `null` for all 71,837 S0 rows). |

The `legacy` block is a migration aid. A future native source (not migrated from S0) may omit it.

### 2.3 Provenance (`provenance.jsonl`)

One line per (document, input) pair. Fields: `document_id`, `legacy_id`, `input_id`,
`input_collection`. Every document has at least one provenance line, and every line points to an
existing document.

### 2.4 Other export files

| File | Content | Deterministic |
|---|---|---|
| `identity_map.jsonl` | One line per document: `migration_key`, `document_id`, `natural_document_id`, `identity_method`, `identity_status`, `official_source_identifier`, `legacy_id`, `material_type`, `source_id`, `source_key`, `notes`. This file is **the** persistent identity store and must be passed back to the exporter on every re-export. | yes |
| `sources.json` | Source registry: name, URL, legacy ids, intermediaries, licence *as stated*, and `rights.independent_verification = "not performed"` with the owner's assertion. It does not claim the rights were independently verified. | yes |
| `snapshot_context.json` | Snapshot fingerprint, `settings`, `release_events`, the original `schema_sql`, the FTS rebuild rule, and a note that `receipts` are not exported (D09). | yes |
| `validation_report.json` | Status, counts, checks, issue summary and examples. | yes |
| `export_manifest.json` | Run times, environment, file sizes and SHA-256, hash specs, limitations. | **no** (run info) |

## 3. Type Registry

A type is a `TypeSpec`: `type_id`, `version`, `description`, `fields` (a list of `FieldSpec`),
optional `validators`, `allow_additional`, `operational`, `id_prefix`, `notes`.

A `FieldSpec` is `name`, allowed Python `types`, `required`, `nullable`, `description`, optional
`choices`.

`TypeRegistry.validate_metadata(type_id, metadata)` checks, in order: missing required fields;
`null` on non-nullable fields; type (a boolean is rejected where an int is expected); `choices`;
unknown keys (extra source fields must go under `metadata.additional`); then the type's own
validators.

**Adding a type** takes one `registry.register(TypeSpec(...))` call and one adapter. The shared
exporter, identity resolver, validator and round-trip code do not change. The test
`RegistryExtensibilityTests` shows this with a synthetic `research_paper` record that is never
added to the real corpus.

Registered (operational) types: `quran_text`, `hadith_text`, `fatwa`.

Specified but **not** registered (`future_types.py`, version `0-draft`, no data, no adapter):
`research_paper`, `institutional_report`, `law`, `regulation`, `government_decision`,
`official_guideline`. Custom types follow the same pattern.

## 4. Identity

### 4.1 Natural keys

| Type | Format | Built from |
|---|---|---|
| Quran | `quran:<surah>:<ayah>` | Tanzil numbering (unchanged from S0). |
| Hadith | `hadith:sunnah.com:<collection>:<number>` | Collection slug and number from the sunnah.com URL. Used only when the key is unique. |
| Fatwa | `fatwa:binbaz.org.sa:<number>` | The site's own fatwa number from the URL path. Not the file sequence number. |
| Future types | `<id_prefix>:…` | Defined per type (e.g. DOI for papers), otherwise UUID fallback. |

### 4.2 Resolution order (`identity.resolve`)

1. If the identity map has an entry for the record's `migration_key` (`s0:<legacy id>` for S0),
   reuse its `document_id`.
2. Otherwise, if the natural key is unique in the batch and not already taken, use it
   (`method=natural_key`, `status=confirmed`).
3. Otherwise generate `<prefix>:uuid:<uuid4>` **once**, store it in the identity map, and mark it
   `method=uuid_fallback`, `status=needs_owner_decision`. A UUID is never presented as an
   official source identifier (`official_source_identifier=false`).

When a natural key is shared by several records, **all** of them get UUIDs. No record "wins" the
natural key by guess. All are kept and the case is reported for an owner decision.

### 4.3 Stability rules

- `document_id` does not change when `text`, `title` or `metadata` change.
- Matching text never merges records. Matching URLs never merge records.
- A collision (two records resolving to one id) is a blocking error.

## 5. Hashes

| Hash | Spec id | Definition |
|---|---|---|
| `text_hash` | `sha256-utf8-v1` | SHA-256 hex of the UTF-8 bytes of `text`. Same as the legacy `text_hash`. |
| `legacy.legacy_content_hash` | `prototype-1-content` | Unchanged legacy algorithm: SHA-256 of canonical JSON of the 12 legacy fields (`id, material_type, title, source_id, source_name, origin_url, collection, reference, text, text_hash, metadata, review_status`). Kept verbatim and re-verified. |
| `content_hash` | `basira-content-v1` | SHA-256 hex of canonical JSON of `{document_id, material_type, title, text_hash, source_id, source_key, reference, original_url, language, metadata, hash_spec:"basira-content-v1"}`. |

Canonical JSON = `json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)`, UTF-8.

`content_hash` excludes `enabled`, `identity`, `legacy`, `schema_version`, `hash_specs` and all run
data. Turning a document off, or re-migrating it, does not change its content hash. Any change to
the covered fields (including a grade change in `metadata`) does.

## 6. Specialized metadata

Extra source fields with no canonical slot go in `metadata.additional` (an object).

### 6.1 `quran_text`

| Field | Type | Notes |
|---|---|---|
| `surah_number` | int 1–114 | |
| `surah_name` | string or null | null: not present in S0. |
| `ayah_number` | int ≥ 1 | Validator also checks `document_id == quran:<surah>:<ayah>`. |
| `riwayah` | string or null | null until documented. The S0 placeholder text is kept as `additional.riwayah_as_recorded` and is **not** treated as an established riwayah. |
| `edition` | string | |
| `numbering_scheme` | string | |

### 6.2 `hadith_text`

| Field | Type | Notes |
|---|---|---|
| `collection` | string | Slug (e.g. `bukhari`). |
| `collection_name_ar` | string or null | |
| `book` | object or null | `{id, id_scheme}`. The id is the intermediary dataset's `book_id`, labelled as such. |
| `chapter` | string or null | |
| `hadith_number` | string | String, because some numbering schemes are not integers. |
| `narrator` | string or null | Verbatim from the input (in S0 this is often an English narration phrase, not a bare name). |
| `isnad` | string or null | |
| `matn` | string or null | Empty matn becomes null. |
| `matn_is_quotable` | bool, must be `false` | Quote `text`, not `matn`. |
| `closing` | string or null | |
| `source_reference` | string or null | |
| `grades` | list of grade entries | See §7. An empty list means *no grade recorded*, not *weak*. |

### 6.3 `fatwa`

| Field | Type | Notes |
|---|---|---|
| `scholar` | string or null | null in S0 (not present in the data). |
| `fatwa_number` | int | Site number. |
| `question` | string or null | Must occur literally in `text`. |
| `answer` | string or null | Must equal `text[answer_span.start:answer_span.end]`. null when it cannot be found literally. |
| `answer_span` | object or null | `{start, end}` character offsets into `text`. |
| `answer_extraction` | string | `literal_label_split_v1` or `not_determined`. |
| `categories` | list | |
| `publication_date` | string or null | null in S0. |
| `audio_url` | string or null | Verbatim. |
| `program` | string or null | Legacy collection (e.g. `fatawaa_aldurus`). |

### 6.4 Document-like future types (spec only)

`research_paper` and `institutional_report` share: `organization`, `authors`, `publication_date`,
`document_type`, `doi`, `page_count`, `topics`, `edition`, `original_file_sha256`,
`extraction_method`.

Legal types (`law`, `regulation`, `government_decision`) share: `issuer`, `instrument_number`,
`jurisdiction`, `unit_key`, `effective_from`, `effective_to`, `legal_status` (`unknown` |
`pending` | `in_force` | `repealed`), `publication_date`, `official_gazette_reference`.

`official_guideline`: `issuer`, `guideline_number`, `jurisdiction`, `publication_date`,
`effective_from`, `topics`.

**Evidence locator** (stored on derived chunks, not on documents): `document_id`, `page_start`,
`page_end`, `section_path`, `char_start`, `char_end`, `locator_source`.

## 7. Hadith grading model

`metadata.grades` is a list. Each entry:

| Field | Meaning |
|---|---|
| `grade_id` | Imported: `<document_id>#grade:imported:<original_field>`. Manual: `grade:manual:<uuid>`. |
| `grade` | Normalized category. **null in this phase** (no normalization vocabulary has been approved). |
| `original_grade` | The grade text exactly as received. |
| `original_field` | Input field the grade came from (e.g. `grade_en`). |
| `scholar` | Grading authority when known. |
| `scholar_basis` | How `scholar` was obtained (e.g. `parsed_from_parenthetical_in_original_grade`). |
| `reference` | Book/page of the grading, when known. |
| `source` | `source_id` the grade came from. |
| `entry_method` | `imported` or `manual`. |
| `recorded_at`, `recorded_by` | Required for manual entries. |
| `status` | `active`, `superseded` or `removed`. |
| `supersedes` | `grade_id` replaced by this entry (corrections). |
| `upstream_category` | The intermediary dataset's own category field (`source_grade`). |
| `notes` | Free text. |

Rules:
- Several grades per hadith are allowed.
- Imported grades are read-only. The API raises `GradeError` on any attempt to change them.
- Owner (manual) grades can be added (`add_manual_grade`), corrected (`correct_manual_grade`: the
  old entry becomes `superseded` and the new one points to it) and removed
  (`remove_manual_grade`: status `removed`; the entry stays for audit).
- No scholar, reference or grade is ever inferred. A missing grade is not "weak".
- Grade changes alter `metadata` and therefore `content_hash`, but never `document_id` or `text`.
- No management tool or UI exists yet. This phase delivers the model, the migration of imported grades, and tests.

## 8. Adapters

`SourceAdapter` (in `adapters/base.py`) yields `SourceRecord` objects and declares its
`sources()`. It may implement `finalize(record, document_id)` (used to set grade ids once the
document id is known), `context()` and `input_fingerprint()`. Everything after the adapter
(identity, hashing, validation, writing, round-trip) is shared.

`SnapshotS0Adapter` reads S0 only through `file:…?mode=ro&immutable=1` with `PRAGMA query_only=1`.
It refuses to run if a `-wal`, `-shm` or `-journal` sidecar exists, or if the file's SHA-256 does
not match the expected value. Provenance rows that point to a missing item are reported as
blocking errors, never dropped silently.

## 9. Validation

Severity: `error` (blocks the export: status `failed`), `warning` (needs attention), `info`
(a known, documented condition such as an unknown optional value).

Checks: completeness against expected counts; uniqueness of document ids, legacy ids and
provenance pairs; schema and registry metadata; text hash; legacy content hash; canonical content
hash; referential integrity (no orphan provenance, no document without provenance); legacy
metadata preservation; identity collisions; registered `source_id` and
`material_type != source_id`; deterministic serialization (checked by re-export).

## 10. Round-trip

`roundtrip.rebuild` builds a new SQLite from the canonical files alone: the original schema SQL,
items with their legacy rowids, provenance, settings and release events. The FTS index is rebuilt
with the frozen `basira_kb/core.py` `normalize()` (its SHA-256 is checked first).
`roundtrip.compare` then opens S0 read-only and checks logical equality. SQLite file hashes are not
expected to match.

## 11. Owner decisions recorded at approval (2026-12-19)

1. The 113 hadith records on `uuid_fallback` keep their current UUID `document_id`s as **permanent internal identifiers**. Their source keys stay unresolved (`identity.status` remains `needs_owner_decision` for the source-key question only). The UUIDs must never be regenerated; always re-export with the saved `identity_map.jsonl`.
2. The original `grade_ar` value is kept (under `metadata.additional.grade_ar_as_imported` and `legacy`). The text «حكم :» is not a grade and creates no grade entry.
3. Grade normalization (`grade`) and handling of conflicts between `source_grade` and `grade_en` are deferred.
4. Source ids `src.tanzil`, `src.sunnah_com`, `src.binbaz` are approved.
5. The fatwa reference format `binbaz.org.sa fatwa <N>` is approved.
6. All additional fields listed in §17 of the S1.2 handover are approved as part of this specification (grade fields `original_field`, `scholar_basis`, `recorded_by`, `status`, `supersedes`, `upstream_category`, `notes`; hadith `collection_name_ar`, `closing`, `source_reference`, `matn_is_quotable`, `book` as `{id, id_scheme}`; fatwa `answer_span`, `answer_extraction`, `program`; technical `schema_version`, `hash_specs`, `identity`, `legacy`).
7. The JSONL layout and its current size (including the duplicated `legacy.metadata`) are kept.
8. The current language policy (document `language` from the source declaration) is kept.
9. Fatwa `scholar` stays `null` until documented.
10. Manual separation of the 338 undetermined fatwa answers is deferred; the full text is kept.
11. Surah names and riwayah will be added later from a documented source.

