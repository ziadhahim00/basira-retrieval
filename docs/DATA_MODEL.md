# Data model

A source key identifies a record in its source. The identity map preserves the stable document_id across edits. Resolve identity through that map when source keys collide. The human-readable reference, source URL and document ID serve different purposes.

| Layer | Purpose |
|---|---|
| Canonical record | material_type, title, original text, language, reference, source_id, source_key, original_url, metadata and enabled flag |
| History | Provenance retains input lineage, even when identical inputs merge. The release journal records later changes. |
| Integrity | text_hash covers text. content_hash detects changes including grade edits. Release identity scopes evidence receipts. |
| Search | FTS5 uses search projections. Dense chunks map back to documents. A chunk is never a replacement citation. |
| Hadith metadata | Multiple attributed grades can coexist. Missing, imported, superseded and removed entries are distinct states. |

Read the [archived schema](CANONICAL_DATA_MODEL.md) for field definitions. Historical P01 paths refer to the original workspace. Inspect the installed canonical/S0 directory for the actual inputs. See [ingestion](INGESTION_GUIDE.md) for the current write interface.
