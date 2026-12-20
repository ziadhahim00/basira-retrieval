# MCP over stdio

Run `Invoke-Basira mcp-config` with the [installed interpreter](OPERATIONS.md). Merge the basira entry under mcpServers in the local client. This output contains machine-specific absolute paths. Regenerate it after moving the installation. Keep it private. The client launches `runtime/app/launch.py mcp` as a subprocess. No HTTP server is required.

Send one JSON-RPC object per line. Wait for initialization before notifying the server. Inspect tools/list before invoking search.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"local-reader","version":"1"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"search_knowledge","arguments":{"query":"فضل الصدقة","top_k":3}}}
```

Check errors and decode the JSON in result.content[0].text. Pass its retrieval_id and selected document_id values in the same session.

```json
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"validate_evidence","arguments":{"retrieval_id":"REPLACE_RECEIPT","document_ids":["REPLACE_ID"]}}}
```

Use the same [request fields and validation policy](API_REFERENCE.md) as HTTP. Allow for cold loading and inspect errors before consuming results. Only retrieval and validation are exposed as tools. The integration requires no connected language model.
