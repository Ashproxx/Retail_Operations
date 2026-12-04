# Integrated architecture

Current multi-agent extension: [coverage and remaining phases](docs/multi-agent/STATUS.md). The existing FastAPI/SQLAlchemy/LangGraph components are being reused; the four-specialist supervisor, password/TOTP flow and React migration are not yet complete. The earlier system and compatibility routes below remain available.

## Explicit schema foundation (1 December 2026)

`app/db` and `migrations` manage a frozen baseline of the 15 SQLAlchemy core tables for new databases. `RETAILOPS_SCHEMA_MODE=migrated` validates the head revision and model/schema match before startup, with no implicit DDL. Existing launchers default to `legacy`. The separate `compose.multi-agent.yml` targets Python 3.11/PostgreSQL 16, waits for a successful one-shot migration, and runs the existing API on loopback port 8005 with isolated volumes. SQLite ledger/planning/model/shopper companion schemas remain separate and are not silently ported or adopted. See [foundation operation and recovery](docs/multi-agent/FOUNDATION.md).

```mermaid
flowchart LR
    pg[Isolated PostgreSQL] --> ready[Health check]
    ready --> migration[Explicit Alembic upgrade]
    migration --> check[Revision and schema check]
    check --> api[Existing FastAPI application]
    api --> core[Scoped SQLAlchemy tools]
    legacy[Current assessment SQLite and worker] --> current[Existing local demo]
```

The new development stack is not a seeded replacement for the current demo. No live PostgreSQL/container result is claimed until those checks run. Local tracing and hosted LLM integration must preserve the user's private-data boundary.

The human-approved candidate composes pinned source implementations without altering their source branches. Domain code remains byte-identical to the approved commits. Shared integration code lives in `app/integration`; changes to `app/main.py`, dependency installation, foundation route expectations and global documentation are the approved SHARED DELTA.

## System

```mermaid
flowchart TD
 client[Authenticated request] --> api[FastAPI schemas]
 api --> auth[Server-owned bearer grants]
 auth --> graph[LangGraph workflow]
 graph --> router[Router plan]
 router --> registry[Agent registry and scope gate]
 registry --> agents[Eight domain adapters]
 agents --> repo[Authorized SQL records]
 agents --> rag[Verified local evidence]
 repo --> aggregate[Results and conflict review]
 rag --> aggregate
 aggregate --> audit[Durable audit and receipt]
 audit --> response[Response with provenance]
```

The router maps intent to registry IDs; the registry maps IDs to source agent contracts and permissions. Database values are validated observations, not generated text. The registry supports inventory, orders, supply, pricing, customer service, returns, forecasting and analytics. Domain model constraints and assumptions remain authoritative.

## LangGraph and multi-agent flow

```mermaid
flowchart TD
 request[Request and trusted context] --> memory[Scoped intent and parameter resolution]
 memory --> route[Route or explicit agent selection]
 route --> gate{Clarification required}
 gate -->|Yes| finish[Aggregate and audit]
 gate -->|No| dispatch[Bounded sequential dispatch]
 dispatch --> authorize[Role and store authorization]
 authorize --> data[Load authorized records]
 data --> validate[Validate domain query]
 validate --> agent[Run domain adapter]
 agent --> next{More planned agents}
 next -->|Yes| dispatch
 next -->|No| finish
 finish --> result[Structured response and human escalation]
```

Maximum eight dispatches per request; no model-generated loops or unrestricted recursive handoffs. Later results record earlier result dependencies. Aggregation combines outputs and produces an inventory/forecast replenishment advisory when low stock and rising demand coexist. Discounts conflicting with stock risk escalate. It does not overwrite observed prices/stock with forecasts. `requires_other_agents` remains an advisory unless already in the explicit approved plan; missing handoff parameters require another query. Sentiment escalations do not send a ticket.

## Agentic RAG

```mermaid
flowchart TD
 document[Administrator document] --> chunk[Clean and chunk]
 chunk --> vector[Local sentence-transformers and Chroma]
 chunk --> sign[HMAC manifest in SQL]
 question[Scoped question] --> allow[Authorize role and store]
 allow --> retrieve[Top-k retrieval]
 vector --> retrieve
 retrieve --> verify[Digest and signature verification]
 sign --> verify
 verify --> coverage[Concept coverage check]
 coverage --> enough{Enough evidence}
 enough -->|Yes| excerpt[Quoted evidence and source metadata]
 enough -->|No| budget{Iterations remain}
 budget -->|Yes| rewrite[Query missing concepts]
 rewrite --> retrieve
 budget -->|No| missing[Insufficient evidence]
```

`SignedRag` adapts the isolated RAG store to the security boundary. Signatures bind all chunk fields, not only text. Invalid/untrusted chunks never reach the coverage step. Manifests and keys require independently protected storage. No embedded instructions are executed. Pretrained semantic quality is an external evaluation task; the test model is lexical.

## Security and audit

```mermaid
flowchart TD
 token[Opaque token] --> grants[Hashed grant and expiry]
 grants --> context[Principal role and stores]
 context --> policy[Authorization before reads]
 policy --> sql[Scoped database query]
 policy --> vectors[Scoped verified retrieval]
 sql --> event[Metadata-only audit event]
 vectors --> event
 event --> chain[Hash-linked local audit log]
 chain --> anchor[Independent retained anchor]
 context --> session[Principal and session key]
 session --> memory[Minimal intent memory and owned feedback]
```

API body roles are rejected. Store access is rechecked after memory lookup. Secrets/raw documents are not included in audit events. Auth/schema failures are sanitized HTTP metadata logs; requests entering orchestration produce durable status events unless the audit backend itself fails, in which case no successful response is returned. One process is required for this local writer; an operational append-only audit backend is future work.

## Provider and data lifecycle

SQLAlchemy transactions make imports all-or-nothing. CSV/XLSX mappings target existing domain schemas explicitly; fixture/source metadata comes from the importer. Tables remain empty until an operator imports data. SQLite is the development default; the repository uses SQLAlchemy for future database adaptation.

Ollama is optional for a separate unverified narrative draft. It receives only the already-produced answer and has no tools or authority. Core facts and escalation remain deterministic. Hosted Azure/OpenAI adapters and Azure deployment are extension work, not implemented services.

## Interactive dashboard

The same FastAPI application serves `/dashboard` and `/dashboard-assets`. Browser fetches call the existing `/api/query`, `/api/chat`, `/api/feedback`, and `/api/audit` routes with an in-memory bearer token. No frontend server, external CDN, or new operational data endpoint is required. The UI renders backend text as text nodes and exposes missing evidence, authorization failures and human review states.

The opt-in `app.integration.showcase` launcher binds only to localhost, creates a disposable database and grant, and loads explicitly synthetic records through the repository. Normal application startup still creates empty tables. See [dashboard guide](docs/integration/DASHBOARD.md).

## Four-module extension (local working implementation)

`app.business` serves Teams & Projects and Business & Clients through the existing enterprise shell. Its explicitly migrated SQLite file is configured with `RETAILOPS_BUSINESS_DATABASE`; startup does not seed or migrate it. Records share store/source boundaries and server-owned grants. A write transaction validates parent links, role rules, expected versions and operation receipts before retaining an immutable history snapshot. Fixed and configured opportunity pipelines use these same records and links, not a separate workflow engine. Dated availability and allocations feed advisory project/capacity scenarios without private salary or performance fields.

Case studies use separate immutable `case_reports` in that local file. CSV inputs are analyzed transiently; reports retain checksums, declarations and results. Only the creating administrator may list/read/export them. Olist topic evidence can contain short review excerpts and remains private. `app.business.review_themes` is a limited keyword/language-hint fallback, not a trained sentiment model. Scoped communication search reads authorization afresh and returns literal quotations rather than generated facts.

`app.ml.operational_forecast` reuses baseline/intermittent models, temporal splits and interval helpers. `app.live_demo.replenishment` reads a consistent ledger/checkpoint/order snapshot for end-of-day simulated policy suggestions; it never places orders. These paths do not promote or alter frozen research models. Shopper analytics and a shared approved-model promotion/rollback lifecycle are still unfinished. See `docs/four-module/STATUS.md` for exact acceptance and `RUNBOOK.md` for local operation and limitations.


### Local shopper analytics foundation

app/ml/customer_segments.py validates explicit roster/order/refund inputs and writes versioned, checksummed RFM snapshots with comparable-scope changes. customer_cohorts.py constructs cutoff-safe repeat-shopper inactivity proxy labels with declared follow-up. customer_evaluation.py compares a fixed logistic classifier and an inactivity rule using chronological training/validation/test cohorts; thresholds use validation only. These are local data-only commands/library functions, separate from business-client accounts. They do not implement authenticated ingestion, dashboard sharing, model approval/serving or independently verified accuracy. See docs/four-module/SHOPPER_SEGMENTS.md.

customer_predict.py adds a local unapproved-candidate batch preview from checksummed data-only evaluation coefficients. It shares feature ordering with cohort/evaluation code, checks scope/time/schema/scales and records timestamp/model/input hashes. Descriptive batch input shift is separated from performance degradation; there is no promotion or production serving.

The authenticated POST /api/retail/shopper-segments endpoint reuses the strict segmentation contract for bounded in-memory supplied-file previews. Admin/management/store-manager access and non-admin store scope are enforced before analysis. Responses are no-store; audit records contain operation metadata. The retail disclosure summarizes groups and downloads a checksummed private snapshot, invalidating pending work on file change/navigation/disconnect. This is not persistent ingestion, shared assignment history or approved model serving.


Planning backups stage a consistent SQLite copy in a sibling temporary directory, validate integrity and foreign keys, close the copy, then publish using an exclusive hard link. Failed copies never receive the final backup name; existing destinations are never replaced. Abrupt process exit can leave an explicitly incomplete staging directory. This local filesystem mechanism is tested at pre/post-publication boundaries and requires hard-link support; it does not claim power-loss or disk-corruption durability.
