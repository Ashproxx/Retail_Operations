# RetailOps interface revamp

The interface from `codex/black-silver-ui` at `c1f62cb` is integrated on `phase-7`. Follow the [design research](UI_REFERENCES.md) and [Phase 7 report guide](PHASE_7.md). The sections below record the original design and its earlier verification. In the integrated inbox, approval and delivery are separate operations. Gmail stays disabled by default.

## Walkthrough for review

1. On the sign-in page, reduce the example sale from two units to one. The six opening units become five, above the sample threshold of four. Increase sales to two and the order review appears. This fictional blazer and generated image are public examples. Changing the quantity reads no store data and creates no order.
2. Sign in and check the briefing date, time zone and simulation label. With retail access, inspect the recorded hours, store coverage, number of stock positions checked and the actual configured reorder threshold. Expand low-stock positions to compare the opening and closing balance for each item and store. Missing coverage must stay visible. A user without inventory access must receive no stock details.
3. Choose **Ask about low stock** when a finding is available. The briefing uses local calculations over that authorized report. The separate assistant and five reports use a dated snapshot. Keep their dates and scopes visible and never combine them silently.
4. In Sales, inspect the automatic comparison above the filters, compare both values and follow the source record where available. Switch clients and confirm the previous results disappear.
5. In Assistant, inspect the recorded routing method, timing and evidence. In Draft inbox, compare versions and check whether a different reviewer has approved the exact draft. Approval does not send a message.

## Local verification for the first pass

The tests used disposable simulated data. The token-based browser fixture runs a daily ledger separately from its dated specialist snapshot. The password fixture exercises sign-in, account recovery and session handling. The local model test uses its own temporary workspace.

| Check | Result |
| --- | --- |
| Production build and packaged assets | Passed. Vite emitted nonfatal Motion module directive warnings. |
| Focused Python regression | 46 passed across briefing, daily parity, reports, authentication, actions and shopper history and models. |
| JavaScript tests | 16 passed. |
| Chrome connected workspace | 40 checks passed, including keyboard questions, report filters, downloads, delayed responses, role restrictions, draft history and accessibility scans. |
| Chrome account and session workflows | 14 checks passed, including the public example, authenticator enrollment, recovery and revocation. |
| Edge and Firefox | Each passed the eight groups in the report subset, including entry screens, briefing, narrow layouts, keyboard, downloads and recovery after a failed request. |
| Linked Phase 3 browser workflows | Passed with disposable fixtures. |
| Local model integration | 20 questions. Qwen 2.5 7B routed six, rules handled fourteen including one clarification. A second account approved a draft without sending it. This checks integration only. Accuracy has no independent measurement. |

See [local verification instructions](PHASE_7.md#local-verification). Browser screenshots and logs are local under `.retailops/revamp-*`. Browser widths of 320 to 1440 CSS pixels were exercised across the runs. Automated accessibility scans cover selected states. No manual screen-reader, physical phone or independent user evaluation has taken place. The full Python suite was not rerun for this pass.

## Linked workflows and daily rollover · 31 December 2026

The linked pages retain their existing permissions and write paths. Only the review layout and supporting read data changed.

| View | What to look for |
| --- | --- |
| Retail operations | Stock check shows a single candidate from up to 100 visible stock positions. The count of low balances covers the authorized selection. The item shows store, variant, closing units and a dated calculation when supported. Changing the policy or switching views never submits a purchase. |
| Sales & movements | The date filter starts with seven calendar days including today. In the aligned demo only completed days are available. The chart and data table use rupees. The JSON download contains only the displayed transaction page, with original units. |
| Saved decisions, shopper reviews and model history | Use the retail view buttons or the briefing links. The open forms stay mounted between retail views. Historical filters, edits and missing evidence invalidate the automatic preview. |
| Employee 360 | The attendance check uses a separate summary request. A roster or employment status cannot establish a clock-in. The admin sees aggregates and only authorized HR can see individual shifts. If every status is unknown, the screen says so. |
| Teams & projects and Business & clients | Each source is checked for blocked tasks or open issues. The earliest recorded due date among flagged items is shown with the owner when available. The review action narrows to the exact matching status. Empty sources stay empty. |
| Source records | Links place keyboard focus on the appropriate authorized section. Reading a table or its chart counts pauses automatic replacement of that section. |
| Daily briefing | The server supplies the next Kolkata midnight. A suspended tab checks the date on resume. An expired report blocks new questions until refresh. Unsent text survives a failed or successful same-scope refresh in memory. Signing out, a different account, a change of role or store access, or restarting the server discards that draft. |

### Local verification

- 82 focused Python tests passed across the daily simulation, authentication, planning, ledger transitions, parity and Phase 7. All 16 Node test files passed. The build, packaged asset check, branch scope check and whitespace check passed. The broad historical regression count in [Phase 7](PHASE_7.md) was not rerun.
- Chrome passed 40 connected workspace checks and the separate Phase 3 browser scenarios. The linked checks passed in Chrome with seven simulated days and Edge with a separate extended history. They covered 320, 390 and 1440 CSS pixels, keyboard interactions, a second-page JSON export checked against visible rows, deep links, report expiry, attendance permissions and source changes. Automated axe scans ran on the 390 and 1440 views and expanded shift records.
- The refresh check used 350 ms simulated latency with download and upload limits of 192,000 and 64,000 bytes per second. One request was delayed and one was interrupted. The same-scope question was restored on retry. These were functional tests with local fixtures.
- The extended check created a disposable demo eight days in the past, then ran the ordinary local catch-up. Its 15 completed days supported a forecast and editable calculation. The proposal stayed unsaved across a view switch. The selected item had zero stock, zero forecast sales and a zero-unit suggestion. The UI warns that sales may be constrained by unavailable stock. The demo created for the user was left unchanged.
- The test cases for blocked work and client issues are explicitly synthetic. The default planning store starts empty. A fresh seven-day ledger must accumulate 14 consecutive completed simulated days before replenishment can produce a forecast.

### Repeat the two linked checks

Use the [local environment](LOCAL_WORKSPACE.md), a current workspace build, Node with Playwright and axe-core available, and installed Chrome and Edge. Check for other running tests first. From a fresh PowerShell session at the project root run

~~~powershell
$env:WORKSPACE_WORKFLOWS_ONLY = '1'
$env:WORKSPACE_BROWSER = 'chrome'
$env:WORKSPACE_OUTPUT_DIR = "$PWD/.retailops/review-chrome"
.venv/Scripts/python.exe -m tests.platform.check_local_workspace
$env:WORKSPACE_WITH_HISTORY = '1'
$env:WORKSPACE_BROWSER = 'msedge'
$env:WORKSPACE_OUTPUT_DIR = "$PWD/.retailops/review-history"
.venv/Scripts/python.exe -m tests.platform.check_local_workspace
~~~

Both runs use disposable databases and temporary accounts. They exercise the local interface without asking the model to grade anything. Local screenshots are under the two output directories. The recurring redesign work ends here. An independent first-use review with the guide, a physical phone and a manual screen-reader walkthrough remain unverified. See the [review questions](UI_REFERENCES.md). No usability score or independent model accuracy is claimed.
