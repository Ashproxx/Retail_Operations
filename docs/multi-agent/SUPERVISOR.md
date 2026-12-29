# Four-specialist supervisor

See [Phase 6 acceptance](PHASE_6.md) for the current field verification, lead-time clarification, local model limits, measured routing results and review procedure. The earlier checks below describe baseline behavior.

The Phase 6 backend baseline connects the **existing** Inventory, Employee, Project and Client Relations registry through a LangGraph route -> execute -> merge graph. It lives inside the current FastAPI application at `POST /api/supervisor/chat`. No specialist calculations, database or approval workflow were rebuilt. The first candidate-enabled React workspace now calls this endpoint at `/models`; see [WORKSPACE.md](WORKSPACE.md). The legacy `/api/chat` retains its compatibility behavior.

## Configuration and request

For a complete local demo, follow the [Qwen workspace guide](LOCAL_WORKSPACE.md). A successfully classified question includes the configured model name in `routing_model`. Rule-based answers and fallbacks leave this field null.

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

The supervisor matches authorized client, project and location names while ignoring case and punctuation. It removes recognized names before classifying intent so a project called `Inventory migration` does not accidentally select Inventory. For a product, use the SKU ID or the full catalog label in name, size and color order, such as `Tees style 1 · S · Black` for Aster Thread. A style can cover several sizes. An incomplete label, conflicting selection or ambiguous match requires clarification. Each question has one client scope.

The session repository stores selected IDs, validated intent enums, an optional fixed topic and a scope/snapshot signature under a separate supervisor namespace. It excludes raw questions, answers, demand percentages, documents and metrics. The existing 24-hour TTL applies. Principal/session isolation, role/store/client-grant changes and snapshot changes prevent reuse. Every dispatched follow-up still passes normal tool authorization, including cache hits. Final audit failure prevents saving new selection state. Conflicts, refusals and unrecognized questions do not replace the previous valid selection.

Example sequence in the same `session_id`:

1. `Overall status for Aster Thread` returns its authorized client portfolio.
2. `And POS rollout?` resolves that client's named project and requests its Project evidence.
3. `What about Juniper Wardrobe?` switches client, drops the previous project/SKU/location/ticket selections and repeats the last requested analysis for the new client.
4. `And projects?` can reuse that selection with freshly authorized cached evidence.

A selector-only reply such as `client-1` can complete a prior clarification. `follow_up: true` explicitly requests continuation. Common prefixes such as `And`, `What about`, `Why` and `Same` also request it. A fresh full question with explicit selection replaces prior context. One turn per principal and conversation runs at a time in each process. A racing turn is rejected to protect selection memory.

The API exposes `selection`, `follow_up_used` and `report_scope` (`client_portfolio` or `selected_records`). The React assistant submits its current selectors with every question and starts a fresh conversation when a selector changes. When testing a switch by name through the API, omit the old client ID to avoid conflicting selections.

## Project conversations

Start with one client and **Whole client** in the project selector. Keep the same conversation for this sequence.

| Question | Evidence |
| --- | --- |
| What is our sprint velocity? | Each project's mean completed points per recorded sprint, with its own sources. |
| What about project-1? | The selected project's velocity. |
| Why is it red? | The recorded rating, highest open risk score, planned hours, leave-adjusted assigned hours and rating rule. The question's assumed color can be wrong. |
| How many hours are we short? | The positive difference between weekly required hours and assigned capacity over the next seven days, if known. |
| Which tasks are blocked? | Counts and up to five task IDs. The project records contain the full list. |
| And project-4? | Blockers for the new project with its own evidence. |
| Same for all projects? | The same question across the authorized client, one result per project. |

The supervisor stores one fixed topic for these questions. A selector-only turn repeats the topic with newly authorized results. A client switch drops the previous project's selection. If the UI still pins a project, choose **Whole client** before asking for all projects. If it pins a client, switch clients with that selector. Changing either dropdown starts a new conversation.

Standalone velocity and blocker questions can use the local classifier. Recognized project rating and capacity questions and scoped follow-ups use local rules. Each cited answer comes from the Project specialist. Missing task records leave the blocked count unknown, and missing capacity or risk data can prevent a rating. The rating rule describes recorded conditions and cannot establish the cause of a delay.

## Demand scenarios and policy questions

Use the same authenticated `POST /api/supervisor/chat` endpoint and a stable session ID. The following questions use the synthetic client Aster Thread.

| Question | Expected behavior |
| --- | --- |
| `Stock for Aster Thread sku-001 at North multibrand store` | Read the item. What-if values stay null. |
| `What if demand rises by 20%?` | Reuse the authorized selection. Show the 14-day scenario, days of cover and whole-unit shortfall. |
| `And demand -12.5%?` | Recompute with the new assumption. |
| `What about +5%?` | A signed percentage alone can revise the preceding scenario in the same conversation. |
| `Which SKUs would run short if demand rises 20% for Aster Thread?` | With no SKU selected, rank home-store shortfalls in the authorized scope. An optional location narrows that scope. |
| `How quickly should we respond to a high-priority ticket for Aster Thread?` | Retrieve the support target from the indexed sample contract. |
| `What about Juniper Wardrobe?` | Recheck access and retrieve that client's own sample contract for the same topic. |

Supply one relative change from -50% through +100%. Explicit 0% is valid. A direction or sign is required for nonzero changes. Conflicting signs, multiple percentages, unsupported horizons and incomplete item selections request clarification. Restate the change after a clarification. Clear a selected SKU before asking about all SKUs. A repeat uses the current request ID for its assumption citation, including on cache hits. See [inventory calculations](INVENTORY_SPECIALIST.md).

The three repeatable FAQ topics are the high-priority support target, stock-mismatch triage and approval of outbound updates. The last two can be asked as `How should we handle a stock mismatch?` and `Do outbound updates need approval?`. Each needs a matching scoped quotation from the local index. Other FAQ follow-ups require restating the full policy question. Recognized topics and demand scenarios use local rules even when Ollama is configured.

## Weekly report follow-ups

Start with `Draft a weekly report for Aster Thread POS rollout` in an authenticated chat. The report needs a client and a project. If the project is missing, reply with its ID or exact name. The report is an unsent preview. Chat cannot create an inbox record, approve it or deliver it.

Use the same session to ask about the report.

| Question | Evidence used |
| --- | --- |
| `Why is it amber?` or `Do we have enough capacity?` | The recorded project rating, its risk rule, highest open risk and leave-adjusted hours against the weekly requirement. The answer uses the recorded rating even if the question names a different color. |
| `Which tickets are overdue?` | Open, overdue, due and missing-date counts as of the snapshot. Up to five overdue examples appear in the answer. The `clients/overdue` source lists every overdue ID across ticket pages when at least one is overdue. |
| `How many tickets opened in the last seven days?` | Ticket creation dates for the seven calendar days ending the day before the snapshot, with the exact start and end dates. |
| `What is the sprint velocity?` | Mean completed points per recorded sprint. There is no conversion to weekly throughput. |
| `Show me the draft` | The same project's unsent draft with its supporting references. |

Each turn rechecks the Client Relations and Project permissions and snapshot, even for a cached report. Conversation memory retains the selected IDs and a fixed topic, excluding the draft, quotations and numeric results. Switching clients drops the old project. Without ticket observations the backlog is unknown. For yesterday's figures use the Daily briefing, which reads the separate daily ledger. The supervisor points previous-day questions there without combining the two datasets.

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

The [local workspace checks](LOCAL_WORKSPACE.md#optional-verification) cover 36 synthetic routing cases plus browser questions against a disposable database. See [STATUS.md](STATUS.md) for results and limitations. Broader conversation coverage and independent quality evaluation remain open. The assistant reads a dated snapshot. The previous-day briefing reads the separate daily ledger.
