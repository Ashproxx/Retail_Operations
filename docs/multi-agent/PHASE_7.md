# Phase 7 · Unified workspace, store operations and reviewed email

The [black-and-silver workspace](UI_REVAMP.md) is integrated from `codex/black-silver-ui` at `c1f62cb`. The interactive blazer example on the access screen uses only temporary page state. After sign-in, the authorized profile controls which workspace loads. See [reports](#try-the-reports) for synthetic analysis and [ledger setup](#provision-a-ledger) for store entries.

## Choose the data source

The [existing local launcher](LOCAL_WORKSPACE.md) still starts the synthetic Phase 6 workspace. Its assistant and client inbox display the synthetic source date. The assistant can draft messages. It has no delivery tool.

For real data, use a separate local process and **new** SQLite database. Never point another launcher at the real ledger. Keep CSVs, grants, audit files and the database outside Git in a private directory. Use the project Python environment with the development dependencies. Build the same workspace UI with `npm ci` and `npm run build:workspace`.

## Provision a ledger

Prepare three UTF-8 CSVs. Header names are exact. Each file accepts up to 10,000 rows and 20 MB. Use identifiers of up to 128 ASCII letters, digits, dots, hyphens or underscores, starting with a letter or digit.

| File | Headers | Rules |
| --- | --- | --- |
| stores.csv | `store_id,client_id,name` | Globally unique store ID |
| products.csv | `client_id,sku_id,name` | Unique SKU within client |
| opening_stock.csv | `store_id,sku_id,quantity` | One row per known position, whole units from 0 to 1,000,000,000 |

Blank quantities and absent positions are unknown. The store and item must belong to the same client. Each client needs both stores and products. Import a current physical snapshot before entering subsequent movements. Never replay events already reflected in opening balances. The displayed data time is the UTC import or latest committed movement time for the selected positions. It does not establish the time of a physical count.

Run the following from the checkout, substituting private paths.

```sh
python -m app.real init --csv-dir /private/import --db /private/operations.sqlite
python -m app.real serve --db /private/operations.sqlite --grants /private/grants.json --weather LAT LON
```

Supply the actual workspace latitude and longitude in decimal degrees. Omitting `--weather` leaves weather unavailable. The weather tool sends only the configured coordinates and forecast parameters to Open-Meteo over HTTPS. It reports the current UTC hour's forecast, with fetch time and attribution. The connector caches forecasts for up to an hour and withholds expired fallback data.

Use a separate operator-managed JSON array of access grants. Provision a unique high-entropy opaque token per user through a private channel. Store only the lowercase SHA-256 hex digest of the token's UTF-8 bytes in the grants file. Each object has `token_sha256`, `principal_id`, `role`, `client_ids`, `store_ids` and optional timezone-aware `expires_at`. Use one principal per grant. Restart after changing grants. Open [Store operations](http://127.0.0.1:8017/models) and enter the token. It stays in tab memory. This loopback profile uses bearer grants, separate from demo passwords and MFA.

Store managers need both client and store grants. Administrators have global access. Only these two roles can record movements. Inventory managers can read stock. Analysts and pricing analysts can read sales. Other roles have no real ledger tools. The app exposes no demo records, email drafts, HR, project or client support integrations in this profile.

## Enter and verify movements

POS timestamps must be at or after the opening import. The signed route treats times without an offset as India time. The unified page reads both stock and sales in one database transaction where both grants apply. Legacy SQLite services refuse the real ledger.

1. Select a client, store and product. Ask “How many units sold?” and “How much stock is on hand?”.
2. Record a sale with a unique transaction ID. The selected units sold increase and known stock decreases together. A return increases returned units and stock. A restock only increases stock.
3. Repeat the identical transaction. The response says duplicate and balances stay unchanged. Reusing an ID for different input fails. Use the original ID after an interrupted request. Never enter the same movement once manually and again under another ID.
4. The page refreshes after entry and polls every 15 seconds while visible. Each question reads a new SQL snapshot, without caching answers. Missing starting balances stay unknown. Sales are gross recorded units since import with returns shown separately. Revenue and historical window calculations are unavailable. The real supervisor uses deterministic tools and explicit selectors. It does not send records to a model.

The legacy real-time and ML launchers stored POS events without applying them to Phase 6 inventory. Use the **real process** for this integration. It mounts the existing signed `POST /api/stream/ingest` route and writes the same `sales_events` schema plus one movement and stock update inside a single SQLite transaction. The browser uses `POST /api/stock/entries` with the authenticated user. It never receives the webhook secret.

Configure `RETAILOPS_STREAM_HMAC_KEY` privately on the server and POS sender only, with at least 32 random characters. Sign the timestamp, a dot and the exact raw JSON bytes with HMAC-SHA256. Send the hex digest in `X-Event-Signature`, Unix seconds in `X-Event-Timestamp`, and the authorized bearer grant. The body uses the existing Sales_Transactions payload with `synthetic` set to false. Keep POS transaction IDs unique across stores and retries. The dedicated real profile does not enable simulator feeds or legacy observation imports.

## Review and release a draft

Drafts created with a recipient have client-facing text ready for review. When adding a recipient to an internal draft, remove the draft marker and internal notes before approval. The outbox blocks Gmail release if the draft marker remains.

Open **Draft inbox** in the synthetic workspace. Specify a single recipient, save the draft and have another authorized reviewer check the exact subject, text, recipient, synthetic date and evidence. Approval alone does not send. The author can revise an unsent approved draft and return it to pending. Revision history preserves the reviewer, time and prior wording.

Keep these settings in the local ignored `.env` file. No credentials are needed for the local outbox.

```dotenv
SEND_EMAIL=false
ALLOWED_RECIPIENTS=
```

For an explicitly enabled deployment, store a Gmail app password under `GMAIL_APP_PASSWORD` in that file, set a comma-separated exact address list and enable `SEND_EMAIL=true`. Environment settings override the file for the switch and allowlist only. Refresh the workspace. The approving reviewer must explicitly choose Gmail release and confirm. The server checks the current version and recipient again. It uses `projectmini2005@gmail.com` through `smtp.gmail.com` port 587 with STARTTLS. The subject always includes the synthetic source and date.

A local outbox entry never auto-sends. A reserved or uncertain delivery is locked. Check the sender's Sent folder and revision history before taking any further action. A successful SMTP handoff cannot guarantee final delivery. Keep sending disabled for tests.

## Regression checks

The integrated UI passed the production build, checks for ten packaged files, 16 JavaScript tests, 40 connected workspace checks in each of Chrome and Edge, 14 Chrome account/session checks and the separate real-store and linked retail workflow checks. The focused Python run passed 113 cases, including the workforce export comparison and mock SMTP tests. Desktop and mobile sizes were browser viewports. No live email, production data or physical phone was used.

Run `python -m pytest tests/platform/test_real_workspace.py tests/platform/test_client_relations.py` and the existing workspace checks. Tests use disposable records, a mocked Open-Meteo transport and an SMTP test double. No customer imports or Gmail credentials are required.

## Unified reports in synthetic mode

The local React workspace uses the existing four specialists. Sales and inventory share the inventory reader. The daily briefing remains the first screen. The assistant keeps its conversation when switching views for the same client. Changing the client clears that conversation.

## Try the reports

Open **Reports** in the left navigation or **Menu** on a phone. The list follows the readers available to the current client and account. Use the top selector to change clients. The date beside the title identifies the synthetic snapshot.

| Report | What it measures | How to check it |
| --- | --- | --- |
| Sales | Completed daily net sales, net units and returns at each SKU's home store | Select a store and product, then compare 7, 28, 56 or 1–60 custom days with the preceding equal period. The start must be within the 365 days before the snapshot. Incomplete observations stay unknown. |
| Inventory | Recorded on-hand units and SKU-location counts at the snapshot | Filter by location and variant. Catalog size and stock units have separate measures. Warehouse and other non-home stock can be opening-only. |
| Workforce | Roster, leave, capacity and assigned hours over seven days | Choose a client or project. Only an admin can select **Entire company**. The four simulated departments are reporting lines including their managers. These groups do not establish an actual HR taxonomy. |
| Projects | Recorded health, tasks, blockers and assigned hours | Compare requirements with capacity or inspect one project. Velocity stays per team. |
| Client relations | Ticket counts, recorded priority, open deadlines and overdue service | Select a project or whole client. Ticket text, private contacts and draft contents are excluded. “Today” refers to the snapshot. |

Each **Automatic check** is a deterministic calculation over the filtered rows. View the contributing record with **View record** when available. Use the chart selector and legend to compare measures, arrow keys on a chart to inspect points, and column headings to sort. The table shows eight rows per page. Select an identifier to inspect the row, then use Escape to return. Motion follows the reduced-motion setting. Values never animate through invented intermediate amounts.

The briefing uses the daily simulation and authorized work revisions. The reports and assistant read the verified snapshot. Compare only like dates and scopes. The three clients' home-store daily sales can be reconciled with the daily ledger in the aligned local demo. Stock across every location includes opening-only positions. The browser fixture for token sessions generates a separate daily ledger for testing. Its dates and balances can differ from the specialist snapshot. The password session fixture does not start a daily generator. The local workspace requires the computer to run or catch up.

## Downloads and permissions

The workspace calls `POST /api/specialists/dashboard` with one section and the selected filters. Add `?format=csv`, `?format=xlsx` or `?format=pdf` for files. Each request checks authentication, scope and source integrity on the server and records the access. The browser includes the displayed report revision in `If-Match`. A changed report returns 412 and offers a refresh. A denied grant takes precedence. The client cannot supply arbitrary output columns.

Each format includes the synthetic label, snapshot date, filter IDs, field units, summary and all filtered rows in original order. Table sort, current page and selected chart series affect presentation only. Revenue is exact integer paise in files and JSON. The workspace shows rupees. Unavailable values are blank in spreadsheets and marked unknown in PDFs. CSV and Excel protect formula-like strings. Files remain the responsibility of the authorized person downloading them.

## Local verification

Use Node 24 and the project's Python environment. Run the following from the repository root on Windows. For a fresh environment install the repository's development requirements first.

```powershell
npm.cmd ci
npm.cmd run build:workspace
.venv/Scripts/python.exe -m scripts.check_workspace_assets
.venv/Scripts/python.exe -m pytest tests/platform/test_phase7.py tests/platform/test_daily_parity.py tests/platform/test_route_authentication.py tests/live_demo/test_live_demo.py::test_fresh_process_initializes_website_schema_before_writer -q
node --test tests/*/*.test.*js
```

Use an isolated Playwright installation as in the workspace workflow. Point `NODE_PATH` at its node_modules directory. Verify loopback ports 18769–18772 are free before running the checks in sequence.

```powershell
$env:WORKSPACE_BROWSER='chrome'
node scripts/check_workspace.cjs
node scripts/check_workspace_sessions.cjs
```

For the report subset use `node scripts/check_workspace.cjs --reports-only`. Choose `msedge` for installed Microsoft Edge or `firefox` with the matching Playwright Firefox binary installed. The browser scripts seed disposable local data. The session check uses temporary credentials and an authenticator. Avoid capturing credentials. No external account or model is required for these tests.

For the actual local model integration, `python -m tests.platform.check_local_workspace` uses a separate disposable demo. The installed model is `qwen2.5:7b` on loopback. A cold request exceeded the default 20 seconds and used the rules fallback. A second run preloaded the model and set `RETAILOPS_LLM_TIMEOUT_SECONDS=90` for that process. It exercised 20 questions, six routed by Qwen and fourteen by rules, including one clarification. It checked the daily briefing, the four linked workflows and separate author and reviewer approval without sending. These are integration examples. Independent accuracy remains unmeasured.

## Local results on 30 December 2026

- The production build, packaged asset check, Ruff checks and formatting, branch scope check and 16 Node tests passed. Vite emitted nonfatal module directive warnings from Framer Motion in the client bundle.
- Chrome passed 37 connected workspace checks and 13 password/session checks. Firefox and Edge each passed the report subset, including file downloads, keyboard chart navigation, an out-of-order client switch and a failed request followed by retry. The automated axe scan reported no violations in the tested desktop sales and five narrow report states.
- The broad Python run began before two corrections. It reported 964 passes, 2 failures and 7 skips. The optional world model import registered tables too early during startup, and the anonymous route test needed a valid dashboard request body to reach authentication. Both passed after the fixes. The final 16-test selection above also covered the daily SQL comparison, all 15 report/format combinations, denied requests and rejection of a stale report revision. The complete suite was not rerun from scratch after those changes.
- A separate 59-test run passed with a disposable loopback PostgreSQL cluster, covering the six database skips. The remaining opt-in 60-second business-store test passed with 2,550 successful replays, 1,021 scoped read cycles and 103 verified restored backups. Counts from overlapping suites are reported separately.

## Remaining verification

The automated checks inspect the accessibility tree, keyboard and dialog focus, run axe on desktop sales and five narrow report views, exercise delayed responses and a failed request, and use 390 and 1440 CSS-pixel viewports. Physical phone testing and a manual screen-reader walkthrough remain open. Try focus order, spoken labels, chart alternatives, paging and the export menu with real assistive technology. A delayed request exercises ordering and loading states only. Performance under a sustained constrained connection is unmeasured. Public deployment and public search indexing are out of scope for this private workspace.
