# Basira · Arabic knowledge retrieval

[العربية](README_AR.md) · [Operations](docs/OPERATIONS.md) · [HTTP & CLI](docs/API_REFERENCE.md) · [MCP](docs/MCP_INTEGRATION.md) · [Release notes](CHANGELOG.md)

An Arabic query can be a topic, a remembered phrase or an exact citation. Basira lets RAG developers search local sources and check that a quoted record still belongs to the active release. It returns source text, references, metadata and a retrieval receipt. It has no LLM and issues no fatwas.

**71,837 records** from [three source families](docs/DATA_SOURCES.md) span 6,236 Tanzil verses, 46,891 Arabic hadith records via open-hadith-data and 18,710 Ibn Baz fatwas. Both profiles use the complete snapshot.

![From source records to verified evidence](media/Architecture.svg)

## Quick start on Windows CPU

Use PowerShell from this directory with CPython 3.13 x64 and SQLite FTS5. Place the supplied `basira-S0.zip` in a sibling directory named `BASIRA_RELEASE_ASSETS`. Leave archives zipped. The installer checks [SHA-256](assets.json). Windows CPU is tested. Linux has not been validated for this release.

[Download v1.0.0](https://github.com/ziadhahim00/basira-retrieval/releases/tag/v1.0.0) · [basira-S0.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-S0.zip) · [basira-model.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-model.zip) · [basira-index.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-index.zip) · [basira-verification.zip](https://github.com/ziadhahim00/basira-retrieval/releases/download/v1.0.0/basira-verification.zip)

**Core** runs Lexical with BM25 and reference recognition using the standard library.
```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
$app = "runtime/app/launch.py"
& $py -I -B install.py core ../BASIRA_RELEASE_ASSETS
& $py -I -B -X utf8 $app build --canonical canonical/S0
& $py -I -B -X utf8 $app verify
& $py -I -B -X utf8 $app search "فضل الصدقة" --top-k 5
```

**Full** upgrades that same database. Add `basira-model.zip` and `basira-index.zip` to the asset directory. Hybrid combines lexical and dense ranks by default. Semantic uses multilingual E5 embeddings. Select `--engine lexical` to request lexical retrieval explicitly. Missing resources produce an error without silent fallback.
```powershell
& $py -m pip install -r requirements/windows-cpu.txt
& $py -I -B install.py full ../BASIRA_RELEASE_ASSETS
& $py -I -B -X utf8 $app engines
& $py -I -B -X utf8 $app search "فضل الصدقة"
& $py -I -B -X utf8 $app search "فضل الصدقة" --engine semantic
```

## Integrate
Start the local UI and HTTP service.
```powershell
& $py -I -B -X utf8 $app serve --open
```

In another shell run the HTTP search and validation client, then generate a local stdio configuration for MCP. The JSON shows a tool call after initialization.
```powershell
.\.venv\Scripts\python.exe -I -X utf8 runtime/app/examples/client.py
.\.venv\Scripts\python.exe -I -X utf8 runtime/app/launch.py mcp-config
```

```json
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"search_knowledge","arguments":{"query":"2:256","top_k":1}}}
```

[Architecture](docs/ARCHITECTURE.md) · [Engine routes](docs/RETRIEVAL_ENGINE.md) · [Data model](docs/DATA_MODEL.md) · [Installation, Linux and tests](docs/OPERATIONS.md)

Register a source, declare its type when needed, dry-run a JSONL batch and activate a validated release. Refresh the vector index for changed content. See the [ingestion and hadith grade guide](docs/INGESTION_GUIDE.md).

## Evaluation

Held-out evaluation with AI-assisted relevance judgments.

| Engine | nDCG@10 | Recall@10 | Precision@10 |
|---|---:|---:|---:|
| E0 | 0.4476 | 0.2937 | 0.3684 |
| Lexical | 0.6044 | 0.4190 | 0.5368 |
| Semantic | 0.6770 | 0.4577 | **0.6895** |
| Hybrid | **0.6969** | **0.4877** | 0.6579 |

Hybrid improved nDCG@10 by about 55.7% relative to the historical E0 baseline. On Windows CPU, Hybrid P95 was 577.5 ms internally and 560.4 ms over HTTP in separate runs. Peak RAM was 1.820 GB and cold start took 21.06 s. The approved suite passed 104/104.

Only 19 of 24 queries entered ranking averages. The pool of 584 judgments was incomplete beyond rank ten and had no independent human review. Hybrid lost hadith recall against Lexical. Results can appear even with insufficient evidence. See [evaluation](docs/EVALUATION.md) and [limitations](docs/LIMITATIONS.md) before reuse.

[MIT](LICENSE) covers owner-controlled code only. Data, model weights, vector index and third-party materials retain their own terms. Preserve the [source notices](docs/SOURCE_REGISTRY.md).
