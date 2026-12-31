# Phase 7 · Unified reports

See the [interface revamp walkthrough and latest verification](UI_REVAMP.md) for the sign-in, briefing, reports, assistant and draft changes.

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
