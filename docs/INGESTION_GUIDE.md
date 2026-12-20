# Maintaining the collection

Use the [PowerShell helper](OPERATIONS.md) on a staging copy with backups. Keep original Arabic wording, identifiers and attribution. Do not apply the examples to the benchmark snapshot.

## Register and ingest

1. Check the source terms and stable key policy. Prepare source.json with a unique source_id such as `src.example` and a nonempty name. Run `Invoke-Basira sources register source.json`.
2. Inspect `Invoke-Basira types list`. Reuse existing types where appropriate. For a new type, adapt the following illustrative spec and run `Invoke-Basira types register type.json`. Generic field validation applies. Custom Python validators cannot be supplied through JSON.
   
```json
{"type_id":"example_note","version":"1","description":"Illustrative note","operational":true,"id_prefix":"note","fields":[{"name":"edition","types":["str"],"required":true}]}
```

3. Write UTF-8 batch.jsonl, one object per line. For a new upsert include source_id, source_key, material_type, title, text, reference, original_url, language, metadata matching the type and enabled. Supply natural_document_id when appropriate. Inspect assigned UUIDs and identity conflicts. For edits use document_id and the changed fields. To withdraw a record use operation `disable` with its document_id.
4. Check the batch report in runtime/app/data/batches. Inspect rejections, quarantine, and proposed inserts and updates. Replace RELEASE_ID below with the staged ID. The built-in validation runs before activation.

```powershell
Invoke-Basira ingest batch.jsonl --dry-run
Invoke-Basira ingest batch.jsonl --no-activate
Invoke-Basira releases list
Invoke-Basira releases show RELEASE_ID
Invoke-Basira releases activate RELEASE_ID
Invoke-Basira verify
Invoke-Basira index update
Invoke-Basira index validate
```

Skip index commands for Core. Schedule a maintenance window for Full. Dense requests can fail between activation and index readiness. Recheck representative references and retrieval after updating. Use `Invoke-Basira releases rollback --to OLD_ID` and verify the earlier release and index if needed. Repeat retrieval after switching.

## Attributed hadith grades

Use a traceable edition and page or number. Substitute real values for the capitalized placeholders.

```powershell
Invoke-Basira grades find "إنما الأعمال بالنيات"
Invoke-Basira grades show DOCUMENT_ID
Invoke-Basira grades add DOCUMENT_ID --grade "VERBATIM" --scholar "SCHOLAR" --source "BOOK" --reference "PAGE" --by "EDITOR"
Invoke-Basira grades edit GRADE_ID --grade "CORRECTION" --by "EDITOR"
Invoke-Basira grades remove GRADE_ID --by "EDITOR"
```

Each write creates a release. Edits supersede manual entries. Remove only an erroneous manual entry. Imported entries stay intact and the history remains visible through show. A grade changes content_hash while preserving text_hash and document_id. Verify and check index readiness after writing. Missing grades express no authenticity judgment.
