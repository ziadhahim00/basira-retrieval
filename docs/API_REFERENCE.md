# Local retrieval contract

See the [Core OpenAPI snapshot](../runtime/app/docs/openapi.json) or GET /openapi.json for the running profile. The service listens at http://127.0.0.1:8770 by default. GET /engines reports availability. Inspect GET /stats for the active collection. Use POST with JSON and a Bearer token for evidence calls. Keep the token in the backend. The server creates runtime/app/data/reader-token.txt on startup.

## Search, then validate before citing

With the server running, use PowerShell 7 in another terminal.

```powershell
$base = "http://127.0.0.1:8770/v2/evidence"
$key = (Get-Content runtime/app/data/reader-token.txt -Raw).Trim()
$headers = @{ Authorization = "Bearer $key" }
$body = @{ query="فضل الصدقة"; top_k=5; material_types=@("hadith_text") } | ConvertTo-Json
$result = Invoke-RestMethod "$base/retrieve" -Method Post -Headers $headers -ContentType "application/json; charset=utf-8" -Body $body
if ($result.results.Count -gt 0) {
  $check = @{ retrieval_id=$result.retrieval_id; document_ids=@($result.results[0].document_id) } | ConvertTo-Json
  $answer = Invoke-RestMethod "$base/validate" -Method Post -Headers $headers -ContentType "application/json" -Body $check
  if ($answer.allowed) { $result.results[0] | Select-Object text,reference,original_url }
}
```

query accepts 1–4,000 characters. top_k defaults to 5 and accepts 1–20. Omit material_types to include all types. Set engine to lexical, semantic or hybrid to override the profile. Inspect status, engine.used, engine.route, reference, release_id and results. Preserve the exact text and attribution. An empty result requires no citation. A denied receipt requires fresh retrieval. A successful receipt only supports integrity. Independently assess relevance and source authority.

Check request fields and credentials on client errors. A 503 engine_unavailable includes a reason such as semantic_index_incompatible. Repair the resource or explicitly request another mode. See the [Python client](../runtime/app/examples/client.py).

## CLI

Using the [helper](OPERATIONS.md), run `Invoke-Basira search "2:256" --type quran_text --top-k 1`. Copy the resulting IDs into `Invoke-Basira validate RETRIEVAL_ID DOCUMENT_ID`. For an explicit dense request use `Invoke-Basira search "فضل الصدقة" --engine semantic`. Use the same data directory and consumer for both operations.
