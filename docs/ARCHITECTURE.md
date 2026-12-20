# Architecture

![Basira architecture](../media/Architecture.svg)

## Write path

The owner registers sources and types and submits records to validation. S0 supplies the canonical records, stable identifiers and provenance. Ingestion builds a new SQLite release and checks the relational projection and FTS5 before activation. The journal preserves the parent chain. An index belongs to a knowledge fingerprint. Activation can therefore precede dense readiness.

## Read path

1. HTTP, stdio MCP and CLI share a tool contract. The Arabic UI uses HTTP. Consumers query the active release with a requested engine or the selected profile default.
2. The adapter resolves the route, loads dense resources lazily and calls versioned code. Stable identities reconnect ranked candidates to intact records. The final stage enforces eligibility and a text budget.
3. A receipt links returned records to a release. The client checks the identifiers it plans to cite. A changed release requires retrieval again. Validation cannot establish theological correctness or relevance.

## Directory contract

`runtime/app` keeps the original nesting under the package root. `frozen` carries six version directories with shipped code, configurations, development rankings and scoped checksum lists. Historical notes inside frozen files describe earlier defaults. Old generic Unix path hints are retained for byte equality. Application paths resolve relative to this checkout. `sprint2` supports canonical parity tests and `sprint3` contains development queries only. Test judgments and original working trees remain outside this distribution. SQLite, receipts, embeddings and user settings are excluded from source control.
