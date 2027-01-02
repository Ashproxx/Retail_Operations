# RetailOps AI

## AI and ML improvements

Verification includes a disposable upgrade from an older Phase 7 snapshot, direct SQL comparisons, browser checks and two local Qwen outage and recovery trials. An upgrade preserves the latest verified observations. It cannot reconstruct older overwritten records. Tests use synthetic inputs and mocked delivery.

The `improvements` branch builds on `phase-7` at `90f526c`. The black-and-silver interface and its assets are unchanged. The [56-item engineering checklist](docs/multi-agent/IMPROVEMENTS.md) tracks fixes, limits and follow-up work. Local review dashboards stay outside the repository.

The supervisor checks explicit client, project, product and store selections. It declines unsupported comparisons, personal risk predictions and profit calculations without costs. Ticket reports separate opening and resolution dates, apply supported filters before counting, and page the matching records. A missing category stays unknown. Meeting actions carry completion evidence. A conflicting active retention rule prevents an automatic answer.

Project ratings require task and sprint reconciliation. Capacity comparisons use matching periods and validated leave and attendance. Separate team skills can cover different duties. Individual combined roles still require the same person to have every skill. Synthetic refreshes preserve historical attendance, planning weeks and supplier dates for the original generation.

Stock forecasts use the most recent 28 complete sales days. Backtests require 42, ABC classifications require 90 and inactivity checks require 120. Reorder gaps describe distance to a trigger. Run `python -m app.specialists.evaluate_forecast --challenger` for the offline promotion comparison. It leaves the operational model unchanged. Shopper release requires improvement over the training base rate on a later two-class cohort. Old artifacts with incompatible code fingerprints use the existing fallback until revalidated.

In real mode, stores may declare an IANA `timezone` in the CSV. Existing imports default to Asia/Kolkata. Daily sales use store-local event times. An optional `--store-weather` JSON file maps stores to coordinates. An authorized manager can submit a physical count for unknown stock, and another authorized reviewer must approve it. Later movements are reconciled before publication. Administrator return exceptions require a unique reference, condition, destination and reason. Damaged or unverified goods remain quarantined.

Gmail stays disabled by default. The reviewer can record provider evidence for an uncertain handoff through the [reconciliation API](docs/multi-agent/IMPROVEMENTS.md#delivery-review). Neither outcome resends the draft.

Supplier feasibility checks run at the integration boundary so the original pinned supplier implementation stays unchanged. Missing inputs remain unknown in the integrated answer.

Retail comparisons now scope sales and stock to the named stores before calculation. Missing fulfillment data leaves delivery counts unavailable. A new order identifier replaces the previous purchase selection or prompts for clarification.

The classic analytics assistant preserves single-day requests, explicit forecast horizons and discount percentages. Return and support decisions carry human-review flags through aggregation. Vendor comparisons with missing demand or inventory withhold purchase recommendations. Client policy lookup withholds ambiguous active retention clauses, and project comparisons rank only reconciled overdue counts.

The real ledger checks returns against sale receipts inside the stock transaction. Supply an original sale ID in \`sale_txn_id\` for a return when multiple sales are eligible. With a single eligible sale, the existing entry screen can return up to the remaining units. A missing or ambiguous receipt blocks the movement. Restocks leave the sales update time unchanged.

## Phase 7 · Black-and-silver workspace, real store ledger and reviewed email

The [sign-in and workspace design](docs/multi-agent/UI_REVAMP.md) from `codex/black-silver-ui` at `c1f62cb` is integrated on `phase-7`. Rebuild with `npm ci` and `npm run build:workspace` after updating. Open `/login` for password and authenticator access or `/models` for the workspace. The stock check on the entry screen is an interactive illustration and never changes a balance.

In synthetic mode, open the daily briefing, assistant, draft inbox and authorized [reports](docs/multi-agent/PHASE_7.md#try-the-reports) from the sidebar or mobile menu. The separate real store process opens the ledger directly after token sign-in.

The browser checks cover the shared photo, typography and responsive sign-in layout, authenticator setup without saving setup keys, dated answers, recipient review and the real ledger’s isolation from the synthetic APIs. Run `node scripts/check_workspace.cjs`, `node scripts/check_workspace_sessions.cjs` and `node scripts/check_real_workspace.cjs` after the build with Playwright installed.

Workforce reports cap each available person’s assigned hours at their weekly capacity, add those hours and divide once by five for the working day. The export regression compares the resulting daily hours across the API, CSV, Excel and PDF.

See [integration checks](docs/multi-agent/PHASE_7.md#regression-checks) for the Chrome, Edge, session, store and export coverage of the combined workspace.

Anonymous access checks cover the real assistant, POS and entry APIs, plus the explicit dispatch operation in the password workspace.

Stock and sales are read together in one database snapshot. The signed webhook rejects sales predating the opening import. Legacy launchers refuse the real ledger. The inbox records each revision’s recipient and delivery state. See the [mobile workflow check](scripts/check_real_workspace.cjs) for the end-to-end sales example.

The default workspace uses dated synthetic evidence. [Real mode and email setup](docs/multi-agent/PHASE_7.md) covers the separate CSV-initialized database, local token sign-in, store movements, signed POS events and optional Open-Meteo forecast. The real assistant reads current authorized unit totals directly from that ledger. Missing opening stock stays unknown. HR, project and client sources are unavailable there.

Drafts stay in the local inbox by default. A separate reviewer must approve the exact text and recipient before explicit Gmail release. Changing either resets approval. Keep `SEND_EMAIL=false` for local use. No background delivery runs.

## Phase 6 · Supervisor and verified answers

The `phase-7` branch starts at `phase-6` commit `1bc10d0`. Pushes run both GitHub Actions workflows with all six jobs and the protected-source checks. The [Phase 6 guide](docs/multi-agent/PHASE_6.md) covers Qwen setup, [SQL comparison examples](docs/multi-agent/PHASE_6.md#reporting-scope) and evidence checks.

- Ask “How many tickets were opened in the past 30 days?” with a client or project selected. The requested measurement includes its actual dates. Yesterday, this week, last calendar week and the previous 7 or 30 days use completed days before the snapshot. A week begins on Monday. The assistant asks for clarification for unsupported intervals.
- Ask “Can this store cover a rise in demand of 12.5% for all SKUs?” with a store selected in **Narrow inventory analysis**. Without a clear current or prior store, the assistant asks for one before querying. Ask about all authorized stores with the location filter cleared for a portfolio calculation. “All stores” excludes the shared warehouse. “All locations” includes it in ordinary inventory totals where authorized. An individual product request needs a SKU and location and cannot use the whole store as a substitute.
- For “What is the lead time?”, specify “project task completion lead time for project-1” or “supplier delivery” followed by “sku-001 at location-2”. Follow-ups use the current authorized conversation.
- “Show tickets and delivery risks” requests both Client Relations and Projects. Each reader checks access separately. Partial answers identify unavailable or restricted readers and retain only authorized evidence. Support backlog questions use the ticket collection. Requests to change stock or close a ticket are refused before dispatch. Explicit combinations such as units sold and ticket counts retain both readers.
- A stock and previous-day attendance question includes the dated hours for the authorized staff. Tests compare the hours with the scoped SQL rows and keep a complete day available when older history is missing. The assistant asks for a project if a request refers to a missing selection. A comparison with an earlier conversation requires the records and dates to compare. Previous-day sales remain separate from attendance to protect the sales snapshot date.
- For a promotion scenario, “demand rose by a quarter” gives a 25% relative change.

A specialist result enters the session cache only after its combined report passes evidence validation and audit. A rejected draft is discarded so the next request reads fresh evidence.

The Ollama adapter checks completion flags, stop reasons, tool requests and token counts. Invalid responses fall back to local rules. The [outage check](tests/platform/evaluate_phase6_outage.py) observes the HTTP request before timeout and verifies that Qwen recovers with the same stock figure.

The [extended conversation check](tests/platform/evaluate_phase6_resilience.py) sends plain-language follow-ups without resupplying selector fields. It interleaves instruction overrides, restricted actions and cross-session probes with authorized reads. Two cold starts recovered the same stock value through Qwen after separate connection refusals and silent timeouts. The 88-turn conversation and 38 isolation probes passed, including 19 refusal and recovery pairs and 41 SQL comparisons.

The [routing evaluation](tests/platform/evaluate_phase6_routing.py) records actual reader steps in addition to planned routes. Its score shows completed uncached reads outside the frozen reference set. Denied steps, cache hits and incomplete calls are excluded from that rate. Two independent answer review files can be compared with `--grades` and `--second-grades` to identify differences in relevance, completeness and overall grades.

The [first frozen evaluation](docs/multi-agent/PHASE_6.md#december-30-evaluation) matched 108 of 120 expected routes. Each of two separate AI reviewers passed 51 answers. The priorities for follow-up are missing details, time windows, calculations and incomplete multi-part answers. The same questions reached 116/120 and then 120/120 after fixes. Those repeat scores measure regression coverage. The latest visible answers received 61 and 62 passes by carrying forward ratings for unchanged text. Human review remains open.

## Phase 5 · Client Relations and RAG

The [Client Relations agent](app/specialists/clients.py) reads client records, dated agreements and meeting minutes from the verified synthetic workspace. Select a client in Assistant and ask “Show meeting minutes”, “Show ticket-001 history”, “Show agreement history” or “What is the ticket retention policy?”. Use client-1 for the ticket example. The retention question returns a cited answer for client-1, a conflict for client-2 and an expiry warning for client-3.

The [Phase 5 guide](docs/multi-agent/CLIENT_RELATIONS.md) covers all 15 existing capabilities, the eight additions, access controls and index setup. A fresh [local workspace](docs/multi-agent/LOCAL_WORKSPACE.md) includes the expanded documents. Existing workspaces pick them up during a manual catch-up. No client messages are sent.

Run `python -m app.specialists.evaluate_clients` for 33 labeled FAQ cases and `python -m pytest tests/platform/test_client_relations.py tests/platform/test_phase5.py -q` for retrieval, history and review checks.

## Phase 4 · Inventory, Employee and Project agents

The [Phase 4 verification guide](docs/multi-agent/PHASE_4.md) maps all 45 requirements to the implementation and tests. FastAPI creates separate [Inventory](app/specialists/inventory.py), [Employee](app/specialists/employees.py) and [Project](app/specialists/projects.py) agents. Each runs independently or through the shared LangGraph supervisor. Only the Employee agent receives the HR decryption key.

The [local workspace](docs/multi-agent/LOCAL_WORKSPACE.md) generates the staffing, calendar and project review records used by Phase 4. Existing snapshots without these records retain the earlier client-scoped calculations.

- **Employees** — Send `{"mode":"company"}` to `POST /api/specialists/employees` as ADMIN for company capacity including unassigned staff. Client and project queries retain their existing permissions. Four weekly allocation totals and seven daily capacity rows show how holidays and approved leave affect staffing.
- **Projects** — `POST /api/specialists/projects` returns team allocation, dated task events including reopenings, cycle time, overdue work and reconciled earned-value measures. See [calculation rules](docs/multi-agent/OPERATIONS_SPECIALISTS.md).
- **Inventory** — Item queries at `POST /api/specialists/inventory` include 14 daily stock projections, promotion-adjusted sales, supplier reliability and sales comparisons over consecutive 7, 28 and 56 day periods. The original forecast remains available for comparison.

Run `python -m pytest tests/platform/test_phase4.py -q` for acceptance tests and `python -m app.specialists.evaluate_forecast` to reproduce the [forecast comparison](docs/multi-agent/INVENTORY_SPECIALIST.md#phase-4-forecast-comparison).

## Phase 3 · Daily data consistency

On refresh, the launcher checks the existing coverage before building a new revision. Existing ticket and leave dates stay fixed as the reporting day advances. Capacity uses leave on the reporting date and the seeded scenario is checked against its original date.

Ask the assistant about yesterday’s sales for a selected client. It checks the snapshot date against the Kolkata business day and shows the sales date, net units and revenue in paise with citations. Compare a client’s figures with the same authorized scope. The daily briefing can cover several clients.

Run `python -m pytest tests/platform/test_daily_parity.py -q` for the four-role website check against SQLite. The PostgreSQL rehearsal replays the same request identities on SQLite, the migrated schema and the restored schema. This keeps request-specific citations comparable while checking the complete specialist outputs.

The [PostgreSQL rehearsal](docs/multi-agent/PORTABILITY.md) compares a synthetic SQLite candidate with a disposable PostgreSQL import and restored copy. It leaves the active website on SQLite. Run `python -m pytest tests/platform/test_ledger_transition.py tests/platform/test_local_workspace.py -q` for local refresh checks. Website acceptance still requires scoped SQL, briefing and assistant comparisons before switching a live workspace.

Each generation includes a `coverage.json` check against the expected SKU, location and date grid. Explicit zeros count as observations. Missing dates, empty tables, incorrect keys and stale snapshots block publication. The website rechecks coverage on startup and requires a current Kolkata business date. Ticket states and leave dates are checked against the deterministic synthetic source. Each revision retains prior observations in `operations-history.jsonl`, with the file digest stored alongside the private snapshot pin. This history covers published snapshots, without inventing intermediate events.

The `phase-3` branch starts from the verified Phase 2 application. Both GitHub Actions workflows cover this branch. The local website reads the daily ledger and the specialist snapshot from the same verified generation. The separate assessment website and its scheduled worker are unchanged.

For an existing local demo, stop the website and back up both `.retailops/local-workspace` and `secrets/local-workspace` separately. Run `python -m app.local_workspace catch-up` before `python -m app.local_workspace serve`. The launcher stages an offline revision, checks previously published sales and reconciles inventory and daily sales before switching to the new revision. Preserve the previous revision for recovery. No scheduler is required.

RetailOps brings **Retail Operations, HR, Teams & Projects, and Business & Clients** into one development workspace with a role-scoped previous-day briefing and reviewable decisions.

**[Run the Phase 6 workspace with local Qwen](docs/multi-agent/LOCAL_WORKSPACE.md)** on `phase-6`. The launcher creates a separate synthetic demo with password and authenticator sign-in. After setup, run `python -m app.local_workspace serve` and open [RetailOps](http://127.0.0.1:8005/models).

## Phase 2 · Account access and security

For the local password workspace, follow the [operator setup and recovery guide](docs/multi-agent/SESSIONS.md). Invitations and reset codes are issued in a private terminal, expire in 15 minutes and work once. The operator delivers them privately. The app does not send email or SMS alerts.

Password requests share a rolling 60-second quota of 30 per address and 120 overall within one process by default. For multiple workers, set `RETAILOPS_AUTH_RATE_LIMIT_URL` on each worker to the same [dedicated SQLite or PostgreSQL store](docs/multi-agent/SESSIONS.md#shared-password-limits).

| When you need to… | What to do |
| --- | --- |
| Activate an account | Choose **Accept an invitation**, set a password, enroll an authenticator and save the ten backup codes. |
| Reset a password | Choose **Forgot your password?** and use an operator code plus a fresh authenticator code or an unused backup code. A successful reset closes every session. |
| Replace backup codes | Open **Account security → Replace recovery codes**. Enter your current password and a fresh authenticator code. All previous codes expire immediately. |
| Recover after losing both second factors | Ask a trusted operator to independently verify your identity. The operator runs `python -m app.auth --action reenroll` in a private terminal. This revokes prior access and requires a new password and authenticator. |
| Review account activity | Open **Account security** to revoke sessions and see the ten most recent security alerts for your account. |

The workspace shows Admin, HR, Manager or Viewer alongside the exact grant when it differs. Each API checks the authoritative grant and client or store scope. The inbox disappears on the next workspace load if client access is revoked. Admin gets aggregate staffing information. Private compensation and individual live attendance require HR access.

The synthetic candidate encrypts names, email addresses and monthly salaries for scoped `HR_ADMIN` access. The legacy employee importer still stores plaintext profiles and a name index. See [HR storage, key recovery and migration requirements](docs/multi-agent/CREDENTIALS.md#hr-privacy-and-storage).

Check a closed, checkpointed SQLite account database with `python -m app.auth.role_audit path/to/auth.db`. The report counts accounts by grant, display role and enrollment status without changing accounts or printing identities.

New local workspaces include Admin, HR, Manager and Viewer. The Viewer can read authorized project and client data for client 1 and cannot create or approve drafts. Existing workspaces keep their current accounts.

The [enrollment and restore test](tests/platform/test_workspace_enrollment.py) enrolls all four demo roles in temporary storage. It exercises a normal restart and a separate SQLite backup restored to a fresh path. Both paths verify the audit anchor, HTTPS response controls, sign-in and scoped access. Run `python -m pytest tests/platform/test_workspace_enrollment.py -q` without touching the live accounts. Each owner must enroll privately. The test uses an in-process HTTPS client and cannot verify a deployed proxy or certificate.

For a stricter check, stop the local workspace and run the following from the repository root. The audit compares the identities, grants and stores against the demo configuration. It prints only aggregate results. Use `--legacy-three-account` with `--workspace-key` only for a workspace created before the Viewer was added.

```powershell
python -m app.auth.role_audit .retailops/local-workspace/auth.db --workspace-key secrets/local-workspace/auth.key
```

After each owner enrolls privately, repeat the offline check with `--require-enrolled`. It requires every expected account to be active with a readable, account-bound authenticator secret. It prints aggregate status only and exits unsuccessfully if any enrollment is pending or invalid. Keep `--legacy-three-account` for an original three-account workspace. An administrator must still verify the owner's identity and private delivery during a recovery rehearsal.

**Verification.** The [session browser suite](scripts/check_workspace_sessions.cjs) uses disposable accounts and the built workspace to check sign-in, invitations, resets, backup-code replacement, re-enrollment and alerts. The [role tests](tests/platform/test_role_access.py) cover the four specialists, supervisor, draft approvals, scope changes and retained application modules. See [credential storage and test limits](docs/multi-agent/CREDENTIALS.md).

Run `python -m pytest tests/platform/test_route_authentication.py -qs` to enumerate registered FastAPI operations under password login. The check separates public setup, login and health routes from disabled email routes and verifies anonymous denial or sign-in redirects for protected operations. Static files and FastAPI's generated documentation are outside this inventory. New operations must pass the same check with a valid request shape.

Run `python -m pytest tests/platform/test_operator_drill.py tests/platform/test_reenrollment.py -q` to rehearse a cancelled and a confirmed recovery using disposable accounts. The Linux CI run also exercises the interactive operator command in a private terminal. A designated administrator still needs to verify the owner independently before a real recovery.

The [legacy browser check](scripts/check_phase3.cjs) uses separate Admin and HR sessions to verify aggregate-only Admin access and authorized HR search, attendance and compensation. It waits for the session and both dataset cards to load, then checks mobile page width after the charts resize. The [workspace browser suite](scripts/check_workspace.cjs) checks the built interface against the running local APIs. These browser runs use synthetic data and loopback HTTP.

## Earlier assessment website

The active daily dataset is the expanded **simulated** apparel scenario. It retains copied-unverified source provenance and immutable history; it does not establish real business outcomes or independent model accuracy. Forecast/shopper model review, saved predictions and replenishment outcomes are documented in the [current implementation ledger](docs/four-module/STATUS.md). Earlier source workbooks remain preserved.

Use `scripts/start-retail-website.ps1` for the earlier shared assessment configuration after checking for an existing server or worker. Follow the [assessment runbook](docs/four-module/RUNBOOK.md) and [email login guide](docs/phase3/EMAIL_LOGIN.md). Local generation requires the computer to be awake.

## Multi-agent development

The new Multi-Agent PDF is tracked in the [nine-phase coverage plan](docs/multi-agent/STATUS.md). Its [Phase 1 foundation](docs/multi-agent/FOUNDATION.md) adds explicit Alembic migrations and an isolated PostgreSQL development configuration. The opt-in [password/TOTP session controls](docs/multi-agent/SESSIONS.md) and [isolated synthetic apparel candidate](docs/multi-agent/SYNTHETIC_WORLD.md) are implemented locally. The four-specialist supervisor and first [React workspace integration](docs/multi-agent/WORKSPACE.md) are now implemented and locally tested. Candidate-enabled servers require `npm ci` and `npm run build:workspace`; the existing active website is not automatically switched. Real-model evaluation, deeper frontend work, data-transition hardening and other current-PDF requirements remain unfinished. Existing data is not automatically migrated or replaced.

## Historical Phase 3 checkpoint

The earlier two-workspace release at `a45b809` passed 209 tests, workbook reconciliation and its own [Linux CI](https://github.com/Ashproxx/Retail_Operations/actions/runs/37178457687). Those results describe that historical release, not all later work. See its [runbook](docs/phase3/RUNBOOK.md), [validation](docs/phase3/VALIDATION.md) and [source audit](docs/phase3/DATA_AUDIT.json). The remaining setup sections below document retained compatibility interfaces.

## Historical Phase 2 compatibility

The prior conversational interface, original eight agents and signed RAG remain available. The following setup/evidence describe that retained Phase 2 interface rather than the new Phase 3 source workspaces.

**Review status: READY FOR HUMAN REVIEW.** All engineering milestones pass against labelled synthetic data: 201 local tests and full Linux CI at `c613603`. [Final report](docs/conversation/FINAL_REPORT.md) and [validation evidence](docs/conversation/VALIDATION.md). Real-data accuracy is unverified; main is unchanged.

**Start the complete website:** [Windows, macOS/Linux and presentation guide](docs/conversation/RUN.md). The new `/assistant` works with a disposable, clearly labelled synthetic demo. No real retail dataset has been supplied; real-data mappings and business accuracy remain unverified. See the [current milestone ledger](docs/knowledge/MILESTONE_LEDGER.md), [import guide](docs/conversation/IMPORT.md) and [methods](docs/conversation/METHODS.md).

```powershell
.\.venv\Scripts\python.exe -m app.conversation.showcase
```

Open the printed `/assistant?demo=1` link, click Connect and paste the temporary token from the terminal. Keep the server running.

## Interactive dashboard / showcase

A responsive dashboard is now available at `/dashboard`: overview, inventory, seven-day forecast, operations chat with evidence and feedback, and administrator audit activity. No frontend build or Node installation is required.

For a disposable demo with synthetic data, stop the existing server and run:

```powershell
.\.venv\Scripts\python.exe -m app.integration.showcase
```

Open `http://127.0.0.1:8000/dashboard?demo=1` and enter the temporary token printed in the terminal. Existing configuration and databases remain untouched. See [the showcase guide](docs/integration/DASHBOARD.md) for the presentation flow and normal-data mode.

## Start locally (Python 3.12)

```bash
git clone --branch integration/conversational-retailops https://github.com/Ashproxx/Retail_Operations.git
cd Retail_Operations
python -m venv .venv
```

Activate with `.venv\Scripts\Activate.ps1` in Windows PowerShell, or `source .venv/bin/activate` in bash. Then:

```bash
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-dev.txt
python -m app.integration.cli init
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

The core application and development setup support Python 3.11 and 3.12. The optional analytics dependencies in `requirements-auxiliary.txt` use Python 3.12 pins; install them only in a Python 3.12 environment when running the full suite below. They include pandas and statsmodels and remain separate from the core runtime and foundation checks.

Open `http://127.0.0.1:8000/docs` and `/health`. Startup creates empty tables; it never loads demo inventory. `init` generates a random local admin token in `secrets/admin-token.txt`, its SHA-256 grant in `secrets/grants.json`, and configuration in `.env`. These are ignored by git and excluded from Docker builds. Do not upload them. For PowerShell, load the token into memory with `$token = (Get-Content secrets/admin-token.txt -Raw).Trim()` and send `Authorization: Bearer $token`. Tokens are opaque random secrets, not passwords. Provision separate grants with role, store IDs and optional timezone-aware `expires_at`; revoke by removing the grant and restarting.

Without a grants file the default runtime denies all authenticated API calls. An explicitly configured missing/malformed grants file fails startup. API payloads cannot claim a role or principal. Legacy operational date defaults use the current UTC day; the conversational business calendar uses configured Asia/Kolkata dates, shown in context. Order queries require a timezone-aware timestamp when supplied.

## APIs

| Endpoint | Purpose |
|---|---|
| `GET /`, `GET /health` | Public service and database health |
| `POST /api/conversation`, `GET /api/conversation/options` | Progressive conversation and authorized choices |
| `POST /api/chat` | Conservative English routing, execution, aggregation and follow-ups |
| `POST /api/query` | Explicit registered agent ID and typed parameters |
| `POST /api/forecast` | Forecast parameters (same envelope as chat) |
| `GET /api/inventory/low-stock`, `/api/inventory/{store_id}` | Authorized inventory results |
| `GET /api/analytics/summary` | Authorized sales/KPI output |
| `POST /api/rag/ingest` | Administrator-only document ingestion |
| `POST /api/rag/query` | Scoped, signature-verified retrieval |
| `GET /api/audit` | Administrator-only verified chain and anchor |
| `POST /api/feedback` | Feedback for a request owned by this principal/session |

Every `/api` call requires a bearer token. `/health` checks the database, not model quality or downstream connector readiness. Validation/authentication/infrastructure errors use 422/401/403/503 (unexpected failures use sanitized 500). Chat/query return a structured 200 response with `data.status`, `requires_human`, and per-agent statuses for clarification, insufficient data, denied operations and domain failures. Never interpret HTTP 200 alone as successful business execution.

Chat JSON (using actual store/SKU identifiers from your imports):

```json
{"message":"Inventory is low but demand is increasing. What actions should be considered?","session_id":"demo-001","parameters":{"store_id":"BANDRA","sku_id":"SHIRT-1","as_of":"2026-09-22"}}
```

The identifiers/date above refer to synthetic demo fixtures; they are not preloaded. On empty data the service returns missing/insufficient evidence. For a low-stock session, `Which products are low in Bandra?` followed by `What about Andheri?` retains the low-stock action and changes the recognized store. Session state stores intent/parameters for 24 hours, keyed by principal and session; authorization is repeated on every call. Free-form conversation memory and broad semantic language understanding are not claimed.

Structured JSON:

```json
{"agent":"inventory","session_id":"demo-001","parameters":{"action":"low_stock","store_id":"BANDRA","as_of":"2026-09-22"}}
```

Supported IDs: `inventory`, `demand-forecasting`, `analytics-reporting`, `pricing-promotions`, `supply-chain`, `order-fulfillment`, `customer-service`, `returns-refunds`. Inspect exact input contracts with `python -m app.integration.cli schema --agent inventory`. Forecasts require store/SKU, orders and returns require store/order; missing IDs are not guessed. Analytics without dates reports the range of available observations. Historical/relative dates outside the supported aliases require explicit parameters.

## Import CSV or XLSX

No real dataset was supplied. The integration stores each domain's Pydantic-validated observed record in a SQLAlchemy JSON payload with indexed agent/store identity. This avoids inventing unavailable production schemas. `stores` holds recognized IDs/names; normalized operational product/order tables and migrations remain future work when a real schema is supplied. `session_state`, `request_receipts`, and `signed_rag_manifest` support the shared services. `Repository.records` authorizes before issuing its structured SQL query. No LLM generates SQL.

Create a source-column to contract-field JSON map, for example:

```json
{"store_id":"store_id","sku_id":"sku_id","date":"observed_on","closing_stock":"closing_stock","reorder_point":"reorder_point","vendor_lead_time_days":"lead_days"}
```

```bash
python -m app.integration.cli load --agent inventory --file your_inventory.csv --mapping inventory-map.json
```

Use `--stores stores.json` to supply an ID/name map such as `{"BANDRA":"Bandra"}`; otherwise IDs are their own names. Use `--fixture` only for synthetic development data. `source` and `fixture` are assigned by the importer. Blank required values, invalid dates, negative stock, duplicate headers/identities and formula cells are rejected; the entire batch rolls back. XLSX reads the active sheet. Limits: 20 MB input, 10,000 rows, 100 XLSX columns. Nested domain values use JSON cells. Existing observations are immutable: a duplicate is an error, not an upsert. No path-upload HTTP endpoint exists; importing is a trusted local operator command.

Different agents have deliberately different record contracts. Map the same real daily-sales file separately into `analytics-reporting` and `demand-forecasting` (e.g. `units_sold` -> `units` for forecasting). Do not assume inventory implies sales, prices, vendors, orders or returns.

## Local RAG

Set these server-owned values in `.env`:

- `RETAILOPS_EMBEDDING_MODEL_PATH`: existing local sentence-transformers model directory.
- `RETAILOPS_EMBEDDING_IDENTITY`: pinned model/revision identifier; changing models requires a new Chroma collection/state location.
- `RETAILOPS_INTEGRITY_KEY`: at least 32 bytes; generated by `init`. Back it up privately. Rotation requires deliberate re-signing/re-ingestion.
- `RETAILOPS_MAX_RAG_ITERATIONS`: default 3, maximum 10.

Models are loaded locally with remote code disabled. No automatic model download occurs. An absent configuration returns 503 for explicit RAG queries; support still uses any available approved local policies and reports the unavailable RAG component. Development only: `python -m app.integration.cli fixture-model` creates a local BoW sentence-transformers model; set the path to `models/fixture-bow` and identity to `fixture-bow-v1`. This tests plumbing, not pretrained semantic relevance. Label documents as fixtures when using synthetic content.

Administrator ingestion payload:

```json
{"session_id":"ingestion","document":{"document_id":"fixture-hours","version":"1","source":"fixture://hours","domain":"support","access_tag":"BANDRA","text":"Customer service FAQ opening hours are nine to five.","fixture":true}}
```

Query payload:

```json
{"session_id":"demo-001","question":"opening hours","store_id":"BANDRA","domain":"support"}
```

`access_tag` is the exact store ID. Domains: inventory, forecasting, analytics, pricing, orders, supply, support, returns. Role/scope authorization precedes retrieval. A SQL-stored HMAC-SHA256 manifest binds all chunk content/provenance fields; Chroma's own hash alone is insufficient. Recomputed hashes without a valid signature are rejected. A crash between vector insertion and manifest commit leaves unsigned chunks unusable. Retrieval is bounded and extractive; query-coverage scores are heuristics. Multiple relevant support documents conservatively escalate for review. RAG excerpts do not assert policy approval or validity dates. Evidence never executes tools.

## Local LLM and later hosting

`RETAILOPS_LLM_PROVIDER=ollama`, `RETAILOPS_OLLAMA_URL=http://localhost:11434`, and `RETAILOPS_OLLAMA_MODEL=<installed model>` configure the local `/api/chat` provider. `draft_with_llm: true` requests a separate `unverified_llm_draft` after successful deterministic execution. It cannot overwrite facts or remove escalation. Failure leaves deterministic results available. Set `RETAILOPS_LLM_PROVIDER=deterministic` for offline testing. The `Provider` protocol is the Azure/OpenAI extension point; hosted adapters are not implemented and there is no automatic external fallback. Azure deployment remains later work.

## Tests and demo

Run the full suite in a Python 3.12 virtual environment with the analytics extras:

```bash
python -m pip install -r requirements-dev.txt -r requirements-auxiliary.txt
python -m pytest -q
python -m pip check
python scripts/check_branch_scope.py
python -m app.integration.demo
```

The demo uses a temporary database, random ephemeral credentials and explicitly synthetic records. It does not modify your database. Tests cover all isolated agent suites plus authenticated API execution, follow-ups, role/store denials, feedback ownership, atomic CSV/XLSX imports, Ollama protocol/failure via mocked transport, actual Chroma/local-model retrieval, and signed-manifest tampering. The unit suite alone does not establish live-model behavior. Separate executed validation scripts verify real Ollama transport/inference and pretrained retrieval on the small synthetic set; neither establishes production answer quality.

## Docker and CI

After local `init`, run `docker compose up --build`. Place an approved local embedding model at `models/embedding` and set its identity in `.env` for RAG. The container exposes port 8000 only on localhost, uses a non-root user, read-only secret/model mounts, a persistent state volume, CPU PyTorch and one worker. On Linux, files generated with mode 0600 must be readable by container UID 10001 through an appropriate owner/group or secret provisioning setup; do not make tokens world-readable. Ollama runs on the host; ensure its local server is reachable from Docker before using optional drafting. No cloud resources are created.

GitHub Actions installs CPU dependencies, runs the full suite, demo, scope guard and Docker build on candidate pushes/PRs with read-only repository permissions. [Expanded CI run 35909119561](https://github.com/Ashproxx/Retail_Operations/actions/runs/35909119561) passed all 178 tests, Docker build, real local-model inference and non-root authenticated container/restart workflows. Measured reports are recorded in docs/integration/VALIDATION.md.

## Limits and trust boundaries

- English routing and parameter extraction are conservative rules; missing/ambiguous inputs request clarification. Confidence is uncalibrated and results expose assumptions.
- No production price changes, purchase orders, refunds, shipments, support tickets or notifications are executed.
- Game-theory/Bayesian/elasticity/fraud extensions remain interfaces or limited labelled simulations as documented in source archives.
- Local audit logs use a single writer. Run one process/worker. Keep anchors independently to detect deletion/full rewrite across restarts; hash chaining alone cannot protect against an attacker controlling both log and anchor. Audit growth/rotation and retention need operational policy.
- Protect the SQL database, filesystem grants, key, session state and feedback. HMAC does not protect against compromise of the signing service. Revocation takes effect after reloading grants/restarting.
- No public internet deployment, TLS termination, rate limiting, enterprise identity, production connectors or operational dataset validation is claimed.

See [ARCHITECTURE.md](ARCHITECTURE.md), [integration report](docs/integration/REPORT.md), [approved source commits](docs/integration/APPROVED_SOURCES.json), and [knowledge graph](docs/knowledge_graph/MASTER_KNOWLEDGE_GRAPH.md). Every original branch README/checklist/graph is preserved under `docs/integration/sources/`.

## Extended validation

The candidate includes explicit development evaluation commands. These download public model weights only when you run the download command; application startup still makes no model downloads. All model inputs below are synthetic. Models and revisions are recorded in `evaluation/models.json`: Apache-2.0 MiniLM-L6-v2 at a pinned commit for embeddings, and SmolLM2 135M through Ollama for a small CPU inference smoke test. No paid service is required.

```bash
python -m scripts.download_evaluation_model --output models/evaluation-minilm
python -m scripts.evaluate_retrieval --model-path models/evaluation-minilm --output validation-output/retrieval.json
python -m scripts.live_ollama_smoke --output validation-output/ollama.json
python -m scripts.container_smoke --with-ollama --output validation-output/container.json
```

The last two commands need Ollama listening on port 11434 with `smollm2:135m` installed; the container command additionally needs the built `retailops-candidate` image and Docker. CI provisions both services and archives only non-secret measured reports. Retrieval uses 12 authored positive queries, six synthetic documents and two negative questions. Thresholds are development regression gates, not production accuracy certification. Container validation checks UID 10001, missing-token rejection, empty-database behavior, authorized query, denied store access, real-model draft, persistence across restart and owned feedback. Generated drafts are bounded to 256 tokens and remain separate from deterministic facts.

## Development branches

- `phase-1` preserves the application code from foundation checkpoint `07f9283` and includes CI configuration and branch validation tests.
- `phase-2` builds on that foundation with authentication, account recovery, role checks and browser tests. Use this branch for ongoing Phase 2 work.

Pushes to either branch run **Multi-agent foundation** and **Integration candidate QA**. Check [GitHub Actions](https://github.com/Ashproxx/Retail_Operations/actions) for the results of a specific commit.

Phase 2 inherits the branch check from [`01deeb0`](https://github.com/Ashproxx/Retail_Operations/commit/01deeb09748006711787a946125fd7dd408fe8e8). All six Phase 1 jobs passed in [Foundation](https://github.com/Ashproxx/Retail_Operations/actions/runs/51931908665) and [Integration QA](https://github.com/Ashproxx/Retail_Operations/actions/runs/51931908661). Track subsequent [Phase 2 checks](https://github.com/Ashproxx/Retail_Operations/actions?query=branch%3Aphase-2) separately.

Run `python scripts/check_branch_scope.py --ci` from a clean checkout with full Git history to reproduce the integration check. The check explicitly accepts `phase-1` and `phase-2` and verifies the pinned source files, reviewed amendments and archived records on both. New phase branches need explicit approval in the scope check and workflow triggers. Run `python -m pytest tests/platform/test_branch_scope.py -q` to check that similar branch names and unreviewed source edits are rejected.
