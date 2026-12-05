# Four-specialist supervisor

The Phase 6 backend baseline connects the **existing** Inventory, Employee, Project and Client Relations registry through a LangGraph route -> execute -> merge graph. It lives inside the current FastAPI application at `POST /api/supervisor/chat`. No specialist calculations, database or approval workflow were rebuilt. The first candidate-enabled React workspace now calls this endpoint at `/models`; see [WORKSPACE.md](WORKSPACE.md). The legacy `/api/chat` retains its compatibility behavior.

## Configuration and request

First configure and verify the separate candidate using [SYNTHETIC_WORLD.md](SYNTHETIC_WORLD.md), [INVENTORY_SPECIALIST.md](INVENTORY_SPECIALIST.md) and [CLIENT_RELATIONS.md](CLIENT_RELATIONS.md). The application constructs the supervisor only when the candidate is explicitly configured. No migration, index build, new account, data replacement or daily-worker change occurs at startup. Reuse an existing development process when appropriate; inspect processes before starting or restarting one.

New settings in `.env.example`:

- `RETAILOPS_SUPERVISOR_PROVIDER=rules`: explicit deterministic intent fallback. It is not a learned model.
- `RETAILOPS_SUPERVISOR_PROVIDER=ollama`: opt-in local model classification through the provider-agnostic `app/llm/client.py` boundary. Requires a configured, available `RETAILOPS_OLLAMA_MODEL` and exact loopback `RETAILOPS_OLLAMA_URL`. Model installation/download is not performed by this code. Local model requests use `RETAILOPS_LLM_TIMEOUT_SECONDS` (default 20).
- `RETAILOPS_SUPERVISOR_TOOL_TIMEOUT=15`: deadline in seconds for each read tool, maximum 120.
- `RETAILOPS_SUPERVISOR_CACHE_SECONDS=30`: verified-result memory-cache lifetime, 0 disables caching, maximum 300. At most 32 entries are retained by the application default.

Use the existing authenticated cookie/CSRF or bearer flow; do not paste credentials into source files or examples. Example JSON for an explicitly selected synthetic scenario:

```json
{
  "session_id": "assessment",
  "message": "Give me the overall status for client-1",
  "client_id": "client-1",
  "project_id": "project-1",
  "sku_id": "sku-001",
  "location_id": "location-2"
}
```

Canonical IDs can also be stated in the question. Multiple IDs of the same kind or a mismatch with structured selections produce clarification before any tool call. An explicit SKU still requires a location. An explicit project/SKU/ticket selects a record-level report; no arbitrary first record is substituted.

With only a client selected, `Overall status for client-1` now requests an authorized client portfolio across the four existing specialists. Inventory counts catalog products separately from stock units and reports the expected/observed SKU-location coverage. Its total is null if any included stock record is missing, stale, invalid or duplicated; duplicate cells are excluded from the partial observed sum. Zero is accepted only as a recorded observation. A store-scoped user sees only granted locations. Warehouse opening-only stock is clearly labelled; these sums are not live ledger balances, forecasts or evidence of lost sales.

Project portfolios reuse the existing per-project calculations, preserve namespaced citations and report individual project rows plus known RAG counts. Portfolio RAG is the worst status only when all projects have sufficient evidence. It does not average team velocity or sum staffing capacity across projects. Empty portfolios or more than 50 projects return insufficient data. Employee and Client totals retain their existing scoped semantics. Denied tools contribute no fabricated total.

## Exact names and follow-up scope

Authorized client, project and location names can be matched exactly, ignoring case/punctuation; there is no fuzzy guessing. Project names are resolved within the selected client, and names such as `Inventory migration` are removed from the intent text so the project title does not accidentally select Inventory. Duplicate names and name/ID conflicts request an explicit ID. The resolver reads only authorized identifier/name metadata, never employee private fields. It does not currently resolve SKU names or compare multiple clients in one question.

The existing session repository stores only selected IDs, validated intent enums and a scope/snapshot signature under a separate supervisor namespace. It retains no raw question, answer, document or metric. The existing 24-hour TTL applies. Principal/session isolation, role/store/client-grant changes and snapshot changes prevent reuse. Every dispatched follow-up still passes normal tool authorization, including cache hits. Final audit failure prevents saving new selection state. Conflicts, refusals and unrecognized questions do not replace the previous valid selection.

Example sequence in the same `session_id`:

1. `Overall status for Aster Thread` returns its authorized client portfolio.
2. `And POS rollout?` resolves that client's named project and requests its Project evidence.
3. `What about Juniper Wardrobe?` switches client, drops the previous project/SKU/location/ticket selections and repeats the last requested analysis for the new client.
4. `And projects?` can reuse that selection with freshly authorized cached evidence.

A selector-only reply such as `client-1` can complete a prior clarification. `follow_up: true` explicitly requests continuation; common prefixes such as `And`, `What about`, `Why` and `Same` also request it. The local fallback supports a bounded continuation vocabulary, not general conversational understanding: unresolved names/phrases request clarification instead of silently reusing the previous client. An elliptical FAQ follow-up requires the policy question to be restated because raw text is not stored. A fresh full question with explicit selection replaces prior context. `Why?` repeats cited evidence; it does not manufacture a causal explanation.

The response exposes `selection`, `follow_up_used` and `report_scope` (`client_portfolio` or `selected_records`) for the future frontend. Only one turn per principal/conversation runs at a time in each process; a racing turn is rejected instead of unpredictably overwriting selection memory. This is not a distributed conversation lock. The website has not yet been wired to this endpoint.

Other examples: `Draft weekly report for client-1 project-1`; `What high priority support target is recorded in the contract?` with client-1 selected; `inventory` with a client/SKU/location selected. The supervisor does not yet parse numerical scenario parameters from prose. It supplies no demand assumption, so item what-if metrics remain null, with an explicit explanation in the cited source; it never inserts a default +20% change. Explicit item scenarios are available through the authenticated Inventory specialist endpoint. Cross-SKU scenario calculations remain unfinished.

## Routing, evidence and access

The optional LLM receives the question and a fixed intent schema, never database rows, credentials, salary/contact fields or retrieved documents. The schema accepts only four agent names and a bounded Client Relations mode. It cannot set scope, roles, SQL, tool arguments, claims or write operations. Model output is untrusted and validated again before use. Invalid/unavailable/timed-out model output uses a labelled local-rules fallback, without external fallback. The wrapper reuses the existing Ollama transport implementation; [Ollama's structured-output API](https://ollama.com/blog/structured-outputs) supplies the JSON-schema format. Redirects, proxy environment settings, hosted destinations, URL credentials and arbitrary paths are refused by the new local boundary.

Server-owned authentication supplies context. Each dispatch rechecks the existing tool's role/client/location scope; tool handlers also enforce their own record membership. Existing permissions are not broadened: MANAGEMENT can use workforce/project/client tools but cannot acquire inventory access from a chat question; HR roles cannot acquire client communications; ADMIN does not gain HR private-field capability. Explicit target Admin/HR/Manager/Viewer mapping is still pending. Direct salary/credential/write requests are declined, but the actual security boundary is the allow-listed read registry and its schemas, not keyword filtering. Private HR mode is never in that registry.

Output includes structured results, selected scope, snapshot date/fingerprint, per-tool status and measured latency, and claims whose `agent/source` references resolve to unchanged specialist record IDs. Headline metrics and evidence appear in the answer. Null values stay insufficient data. Sample quotations are labelled untrusted evidence, not instructions. Deterministic merge uses JSON metrics and sources; a model-generated paraphrase cannot replace facts. Different result snapshots are withheld. A result whose identity/date/fingerprint differs from its pinned reader is rejected.

The current cross-agent calculation joins Employee and Project evidence for the same selected project: only when their assigned-capacity values agree and are below the recorded requirement does it report a capacity shortfall. It does not infer that leave caused velocity or delivery changes. Supplier-to-project causal links are not manufactured from co-occurrence.

## Concurrency, cache and audit

- Independent tools run concurrently in a pool of at most four threads, shared across requests. At most eight supervisor turns are admitted; saturated capacity returns busy/unavailable rather than adding an unbounded executor queue.
- Conversation selections persist separately from the in-memory result cache. Their 24-hour expiry does not keep cached metrics alive; the cache retains its own 30-second default expiry and fresh authorization/hash checks.
- A timeout withholds the result but **does not kill a synchronous read**. Its worker slot remains occupied until it actually finishes. Late results cannot populate the cache; late exceptions are consumed without exposing their contents. Shutdown waits for admitted reads to finish. These are bounded local controls, not process-level cancellation or distributed execution.
- Cache keys include principal, role, session, location grants, tool, pinned snapshot identity and validated arguments. Every hit rechecks current permissions and the candidate file hash, then records a fresh audit event. Weekly-report hits also recheck the Project dependency's permission and snapshot. Returned results are copied, and entries are bounded/expiring. Cache is memory-only and clears on restart.
- The existing append-only local audit chain records actual tool calls and the final supervisor outcome, authenticated actor, record IDs, routing and measured time. Raw questions/provider text/private values are excluded from the supervisor event. Audit failure withholds the answer. Busy/denied/timeout steps are included in the final outcome. A timed-out tool can have a later completion audit; the final response trace remains the authority for what was delivered.
- LangGraph runs with hosted tracing disabled. Per-request traces are returned locally; input/output tokens are included only when the local provider supplies valid counts. Cost is null, not an invented zero. Legacy audit confidence remains zero for schema compatibility, not a model-accuracy estimate.

## Verification and open acceptance

Automated checks cover real migrated SQL tools, actual HTTP authentication, claims/snapshot integrity, cross-agent capacity, scoped partial answers, private/write refusal, ambiguous requests, concurrent dispatch, timeout saturation, late-result disposal, cache copying/expiry/revocation/dependency checks, sanitization, audit failure and bounded local-provider HTTP with mocked transport. HTTP/provider fixtures do not establish real-model quality.

The previous selected-record acceptance returned all four tools, 80 cited claims and 44 source groups; stock for the selected SKU was two units and the selected project's RAG was amber. A repeated query used verified cache entries; the FAQ returned a cited 48-hour **sample** target from the existing local index. Local evidence: `.retailops/multi-agent/supervisor-smoke-20261202.json` and its `.jsonl` audit.

The 3 December portfolio acceptance against the same preserved 18-month candidate returned four tools, 56 cited claims and 57 source groups. Client-1 had 64 catalog SKUs, 192 observed SKU/location cells, 33,491 snapshot units and 3 projects; the stock sum was checked independently with SQL. Named-project continuation, switching to client-2 without the previous project, an authorized cache repeat and a store-only inventory scope passed. The candidate hash stayed unchanged and the synthetic audit chain verified. Session state uses a separate acceptance database; the active worker/configuration was not changed. Evidence: `.retailops/multi-agent/portfolio-smoke-20261203.json`. These are synthetic snapshot quantities, not real retail outcomes or today's live data; the snapshot remains dated 2026-12-01. No LLM or outbound messaging was used.

See [STATUS.md](STATUS.md) for exact test counts and the latest verification state. Whole-client aggregation and conservative exact-name/selection continuation now have implementation and focused acceptance. Actual local-model routing/quality, broader natural-language conversation and numerical scenario interpretation remain open; no Ollama runtime/model was found in this checkpoint. The first Phase 7 React entry now connects the endpoint, completed execution evidence and draft inbox. Charts, exports, fuller navigation and broader auth/browser acceptance remain. Phase 8 still needs the dedicated 30-50-question evaluation, adversarial/quality/load coverage and local observability/CI acceptance. The existing live daily dataset, worker and legacy website were not switched. No claims of completed Phase 6, finished PDF acceptance or production readiness are made.
