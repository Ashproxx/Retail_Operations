# Local planning workspace

For current product scope and build order, use [the multi-agent reconciliation](../multi-agent/SCOPE.md) and [status](../multi-agent/STATUS.md). This runbook documents retained local workflows and recovery; it does not authorize rebuilding older features or make every historical gap a gate for the latest PDF.

This is an incomplete local development implementation on `codex/black-silver-ui`. See STATUS.md for acceptance and remaining work. Do not treat scenario outputs as staffing approvals, actual financials or delivery guarantees.

## Initialize and start (PowerShell)

Run from `C:\Users\User\Desktop\Retail_Operations` with the existing virtual environment. Initialize only a separate planning database; the command rejects an existing unrelated database and does not seed records.

```powershell
.venv/Scripts/python.exe -m app.business migrate --database .retailops/four-module/planning.db
.venv/Scripts/python.exe -m app.business check --database .retailops/four-module/planning.db
$env:RETAILOPS_BUSINESS_DATABASE = (Resolve-Path .retailops/four-module/planning.db).Path
Get-NetTCPConnection -LocalPort 8003 -State Listen -ErrorAction SilentlyContinue
```

If a server already owns that port, inspect its process and reuse it. Restart only the known development server when loading Python changes. With the port free and the existing seasonal database available:

```powershell
.venv/Scripts/python.exe -m app.live_demo launch --database .retailops/live-seasonal/retailops.db --port 8003
```

Open `http://127.0.0.1:8003/models` and use the launcher's temporary local token. Tokens expire; never save them in source, documentation or browser storage. Server launch alone does not start the seasonal worker. Use the existing `docs/live-demo` runbook for worker generation, bounded catch-up and reconciliation. Both local server and worker require the computer to be running.

Without RETAILOPS_BUSINESS_DATABASE, planning endpoints report that configuration is required. Startup never initializes or replaces the planning database. The older retail/employee routes continue using their existing database.

## Workflow and roles

Choose a source before entering records. Create an account and team, then dated membership, project and tasks. A task owner must have membership covering its due date. Project baselines are retained; proposed changes are separate records. Choose a method and record the reason, including an override of the rule recommendation. Commitments and requirements require explicit human review. No communication, proposal or agreement is sent or signed by this application.

Admin, management and store managers can manage planning within their server-granted store scope. HR administrators can maintain planning memberships; this is separate from private HR access. Team leads see their assigned project context. Employees see their own tasks and membership plus related milestones, and can change only their task status. Revision history is not exposed to employees. New roles do not gain private employee-profile access automatically.

Every edit includes the version read, a unique operation identifier and a reason. A conflicting revision is rejected; refresh and review before trying again. Reusing an operation identifier with different content is rejected. Parent links and source labels cannot be rewritten to move old history into a different scope.

## Capacity and pricing scenarios

From a business opportunity choose **Review capacity & pricing**. Select the team, delivery window, required hours and skills. Adjust hypothetical extra staff hours, proposed price and optional hourly/other costs. Currency comes from the opportunity; all monetary inputs are minor units (for example, paise for INR). No exchange rates are inferred.

The calculation prorates weekly availability and allocations across each member's declared working days within effective dates. It sums nonnegative free daily capacity; an overloaded day does not erase spare capacity on another day. Holidays, leave, skill-specific effort and sequencing are not known. Task estimates are not added to allocation hours a second time. Hypothetical extra hours do not automatically supply missing skills. Cost rounds up to the next minor unit; unknown hourly cost keeps cost and margin unavailable. These are transient estimates, not saved proposal versions or actual financial records.

## Backup and recovery

Create a consistent SQLite backup with a new destination name. The copy is staged beside the destination, checked for SQLite integrity and foreign-key violations, then published without overwriting a prior recovery point:

```powershell
.venv/Scripts/python.exe -m app.business backup --database .retailops/four-module/planning.db --output .retailops/four-module/planning-backup-20261105.db
.venv/Scripts/python.exe -m app.business check --database .retailops/four-module/planning-backup-20261105.db
```

For recovery, stop the owned server and point RETAILOPS_BUSINESS_DATABASE to the verified backup or a separate local copy. Start the server and compare records and history before resuming writes. Preserve the original database for investigation; do not overwrite it. This switches only planning data. Seasonal operational recovery is a separate procedure. There is no destructive downgrade migration; disabling the configuration removes planning access without deleting data. Backups contain the same private information as the source and must remain local and access-controlled.

Version 2 adds an isolated `case_reports` table and immutable-report triggers. Stop the owned server, create a new backup, explicitly run the same `migrate` command, check integrity, then restart. Existing planning records and history are preserved. Current code can read version 1 planning databases, but saved report actions require version 2 and otherwise return an actionable configuration message. Older code supporting only version 1 must use the pre-migration backup rather than the migrated file. Reports created after migration will not exist in that backup; keep both copies.

## Evidence and case-study boundaries

Communication extraction uses English keyword rules over quoted passages; non-ASCII text is flagged for review, not reliably language-detected. Extracted candidates do not create approved scope automatically. SEPM weights are versioned heuristics, not learned probabilities.

Admin-only A/B and Olist forms accept manual CSV files under 1 MB per table with licence confirmation. Version 2 saves immutable reports, declaration inputs and file checksums in the local planning database, separate from operational records. Raw CSV text is not retained. A report is visible only to its creating administrator, including the saved-report list and read endpoint. Identical inputs, actor and analysis version reuse the same report; changed inputs produce another report. Use **Saved case reports** to page through earlier results, reopen them and download authorized JSON evidence. Downloaded reports may contain source order IDs and must stay private.

The forms display required columns. Duplicate headers and IDs are rejected; surrounding field whitespace is normalized before checking identities. A/B requires one assignment per user and a mature follow-up window; it reports assignment imbalance and association-only conclusions when randomization is unverified. One optional binary guardrail and prospective approximate sample planning are available as described below; additional guardrails and sequential testing remain unimplemented. Olist retains BRL and Brazilian geography, excludes undelivered orders from delivery cohorts and aggregates item/review grain before joining; it does not establish causal effects.

## Checks

```powershell
.venv/Scripts/python.exe -m pytest tests/business -q
node tests/business/workspace.test.cjs
.venv/Scripts/python.exe -m pytest -q
```

Review STATUS.md for the last observed results. Browser acceptance and full PDF completion are not implied by passing unit tests.

### Communication evidence search

Teams/projects and Business/clients offer **Search notes** for managers and team leads. Choose the record source, enter literal terms, optionally restrict to a project, and page through matching quotations. Every request reads current authorized records again; results expose source revision, date, store, account/project and exact quoted passage. Searches are POST bodies so note terms do not enter URL access logs; the audit event contains metadata only. Results are not cached. This is local case-insensitive substring matching of all query terms within one passage, not semantic search, language detection, translation or a generated answer. Conflicting statements remain separate quotations requiring human review. Numeric totals and current operational state must still come from the scoped operational views. No external model or service receives these notes.

### Optional experiment guardrail

Predeclare one binary adverse-event guardrail before looking at results. Enter its name and include `guardrail_outcome` for every assigned user in the experiment CSV: 1 means an adverse event, 0 means none. It must use the same declared follow-up window as the primary outcome. Missing/nonbinary guardrails reject the import instead of silently dropping users. Both metrics use the same mature-user cohort. With a guardrail, both Newcombe-Wilson intervals use 97.5% confidence (Bonferroni adjustment for the two-metric family); without one, the primary remains 95%. The report shows adverse-rate differences and uncertainty, never an automatic winner or safety certification. Randomization and fixed-horizon declarations still govern interpretation; association-only and interim results remain labelled. Prospective sample planning is available as described below. More than one guardrail and sequential testing are not implemented. New immutable reports use case-analysis-2; existing saved reports remain unchanged.

### Prospective experiment sample-size assumptions

Optionally supply both planned_control_rate and planned_treatment_rate strictly between zero and one, plus planned_power (default 0.8, allowed 0.5–0.99). Rates must differ by at least 0.000001. Leave both blank for no estimate; the tool never derives planning assumptions from uploaded outcomes. For planning, the treatment allocation must be between 0.001 and 0.999. Counts are approximate mature independent users per arm using a two-sided normal approximation with Cohen h, rounded upward and adjusted for the declared allocation. Per-metric alpha is 0.05 for primary-only analysis or 0.025 with the guardrail. This plans the primary effect only: it does not certify guardrail power, compensate for attrition or clustering, set runtime, or authorize stopping based on observed results. Reports use case-analysis-3; older reports retain their original version and results.

### Project capacity and team work in progress

Planning insights now attach current/future allocation overload checkpoints to each affected project, with member and allocation IDs. The same authorized capacity calculation supplies both member and project views. Historical-only overloads are excluded from current project health. Team summaries show the declared SEPM method, configured WIP limit, visible in-progress/blocked task IDs, count and advisory over-limit flag. Blocked tasks still consume WIP; backlog/completed tasks do not. Limits are advisory, not enforced task-transition constraints. Counts use current saved task status rather than a reconstructed historical snapshot. All summaries use only authorized records in the selected source: hidden work may exist, and an empty conflict list does not prove global availability or measured productivity.

### Simulated replenishment review

Open Retail Operations → Daily operations → Plan replenishment. Enter a generated-catalog store/SKU, lead time (1–30 days), review period (1–30 days), and fixed safety buffer (0–100000 units). POST /api/demo/replenishment uses the existing analytics/store grants. No purchase or replenishment order is saved. The policy is `fixed-buffer-1`: max(0, ceil(forecast over lead + review days + safety buffer) - closing stock - scheduled inbound in the window). It uses yesterday's closing stock, not today's live balance. A negative daily projection before arrival requires review; end-of-day projections cannot establish intraday availability.

The history requires 14 consecutive days with all ten generator slots committed, ending yesterday; up to 180 days are used. Zero sales are permitted only on these fully generated days. Copied ranges and gaps stop history. Run the documented bounded catch-up command when history is stale. Returns change stock but do not reduce gross sales demand; linked sale reversals/replacements revise gross history. Later corrections known at calculation time are included, so this is not a historical as-known-at-cutoff backtest. Unknown opening stock yields no quantity. Overdue inbound and arrivals beyond the window are excluded from available supply. No probabilistic service-level claim is made. The API returns forecast validation, source hashes and individual scheduled orders; expand the UI calculation/history/source sections for evidence.

### Configurable opportunity pipelines

In Business & clients, choose Pipelines → New Pipeline. Supply the store, source, name, reason and ordered stages (one lowercase key per line, letters/digits/underscores, maximum 40 characters). Include enquiry first and won last; do not include lost, which is always a separate terminal exit. There must be 2–12 unique ordered stages. Example: enquiry, discovery, proposal, legal_review, won. Management/admin/store-manager roles can manage pipelines within their stores; HR, team leads and employees cannot.

Choose the pipeline when creating an opportunity, or leave Standard pipeline selected for enquiry → qualification → proposal → negotiation → won/lost. Each enquiry starts at enquiry. Forward changes advance at most one stage; backwards review is allowed before closure. Won/lost require a closure reason and cannot reopen. Every update uses the existing optimistic version check and records its actor/reason/history. Once linked to an opportunity, pipeline stages are immutable (the name can be corrected); create another pipeline for a revised process. Existing opportunities cannot switch pipelines. These are planning records, not accepted contracts or sent messages. No new database migration or seed is required for this record type.

### Olist review topic mentions

Optional review CSV columns are `review_comment_message` and `review_creation_date` (source-local ISO timestamp). Missing text/date remains missing. `review-mentions-1` reports five keyword topics: delivery timing, delivery, product quality, packaging and service. Only reviews linked to eligible delivered orders are analyzed. Each order counts once per topic within its late/on-time cohort, even when it has several reviews; text coverage and supported-language coverage are reported separately. Empty or unsupported text must not be interpreted as absence of complaints.

Language identification is an unvalidated conservative cue-word fallback: two distinct Portuguese or English cues and no cues for the other language are required. Mixed, short or unsupported text is `undetermined` and skipped. Matching uses case/accent-insensitive whole words; there is no translation, sentiment inference, negation resolution or measured classifier accuracy. “No delay” is a timing mention, not an assertion that delivery was late. Ratings and delivery associations remain separate observational results.

The report contains exact quotation windows with review/order IDs, supplied review date, and Unicode code-point offsets in the trimmed imported message. Evidence is capped at the first 50 matching reviews in review-ID order; the report discloses omitted evidence and computes counts over all eligible reviews. This is not a representative sample. Saved reports and downloads now may contain private review excerpts; keep them local. No raw CSV file or external model call is required. New reports use `case-analysis-4`; prior immutable reports retain their earlier results. Reanalyzing creates a versioned result instead of rewriting history.


### Finding planning records

Choose View records, then search by name/title, principal/owner or status/stage. Search is case-insensitive within already-authorized records of the selected source and type; spaces also match underscore-separated state names such as In Progress. It does not search private records or communication bodies. Refresh keeps the query; changing source, record type or disconnecting clears it. Clear search restores the selected collection. Task columns show filtered counts and each card exposes owner, due date, priority and estimate; absent values stay Not recorded, while zero estimates remain zero. These are recorded plans, not inferred productivity or actual hours.

Recovery regression now includes four simultaneous writers with idempotent retries and 16 concurrent snapshot rounds on isolated fixtures. Every snapshot is checked for complete record/history/receipt revisions, valid links and SQLite integrity; recovery copies support further writes, preserve scope and immutable history, and refuse overwrite. This is bounded automated acceptance, not prolonged load testing or a live server disaster-recovery drill.


### Client account overview

In Business & clients, select Accounts and choose Account overview. This read-only view groups active projects, approved (not candidate/fulfilled/withdrawn) promises, recorded meetings, open issues and follow-ups on open communications or nonterminal opportunities. The account's recorded owner and renewal date appear above the groups. Completed projects and resolved issues are excluded from their active/open groups; closed meetings remain meeting history but their follow-ups are excluded. Project dates are baseline due dates, promise/issue dates are due dates, and meeting timestamps retain the supplied time zone.

Only records already loaded for the current account, store, source and granted access appear. Every row retains its source ID and revision; missing dates/owners remain Not recorded. Empty groups do not prove that no hidden work exists. Refresh clears the overview so reopen it after refreshed data arrives. There is no risk score, inferred delivery outcome, external message or financial calculation in this view.


### Client review suggestions

**Planning insights → Follow up aging** lists overdue communications and nonterminal opportunities, oldest first, with owner, account, source kind/ID/revision, recorded follow-up date and calendar days overdue. Counts use inclusive 1–7, 8–30 and 31+ day bands. Due-today/future records, closed communications, won/lost opportunities and missing dates are excluded. Counts represent source records rather than unique clients or contact attempts. Only authorized records in the selected source contribute; zero counts do not establish complete coverage. The selected date is a comparison date against current saved state, not a historical snapshot.

Client review suggestions are available under **Planning insights → Accounts → Review suggestions**. Recorded open issues, overdue approved promises and overdue open follow-ups produce source-linked review actions. A supplied renewal date within 30 days (inclusive), today or in the past produces a request to verify agreement status. Missing dates remain missing. These use current visible saved records and the selected comparison date, not a reconstruction of historical account state or a predictive health score.

When review items exist, a generic follow-up draft is shown for human review. Verify source records, recipient and permission before using it. Nothing sends messages, changes prices or accepts contracts. Suggestions are calculated on demand; approvals and review decisions are not persisted. Empty suggestions do not prove account health or completeness of access.

### Shopper analytics foundation

See SHOPPER_SEGMENTS.md for the explicit stable-ID input contract, local RFM snapshot/change commands and chronological inactivity evaluation. These commands do not modify operational databases or supply an authenticated shopper dashboard. The sample JSON is simulated; do not apply generated identities to anonymous sales. Keep input files and reports local.

The Retail Operations shopper disclosure now supports management-authorized supplied-JSON previews and private snapshot download, with server-side store scope. It does not persist imports. See SHOPPER_SEGMENTS.md; restart only the inspected owned server to load the new route.


### Planning process-crash acceptance

Run the isolated regression with:

```powershell
.venv/Scripts/python.exe -m pytest -q tests/business/test_crash_recovery.py
```

The test starts a separate Python writer on temporary fixture databases and exits it without cleanup after history insertion, after idempotence-receipt insertion (both before commit), and after a committed save before the caller can receive its response. The first two cases must recover the unchanged prior revision; the last must retain the committed revision. Retrying the same operation ID must produce exactly one new revision and receipt. Each recovered database and a fresh backup are checked for SQLite integrity, valid links, matching snapshots and receipts.

For an interrupted real request, reconnect and reload before deciding whether another change is needed. Reuse the original operation ID and identical request if retrying an unacknowledged save; a new operation ID is not proof that the original failed. Preserve the database and recovery points. These tests cover abrupt writer-process exit under the configured local SQLite connection, not power loss, disk corruption, operating-system failure, prolonged load or a live-server recovery drill. They never stop the user's server or touch operational data.


### Backup publication failures

A missing source, interrupted copy or failed integrity check no longer creates an empty final backup file. The final destination appears only after the staged SQLite copy is verified and closed. Publication uses an exclusive local hard link, so a competing process creating that name cannot be overwritten. The destination filesystem must support hard links (for example, local NTFS); unsupported filesystems fail rather than fall back to an overwrite-prone operation. Use a new name on a supported local filesystem.

Ordinary errors clean the staging directory. Abrupt process or OS termination may leave a `.planning-backup-*` directory beside the intended destination; treat its `pending.db` as incomplete, not a recovery point. Preserve it for investigation if needed and rerun the backup with a new destination name. This publication rule prevents misleading final filenames, but it is not a guarantee against disk failure or power-loss durability. Keep backup data private and verify recovered application records before resuming work.

### Sustained planning contention acceptance

The opt-in soak uses pytest temporary simulated databases, four concurrent writers with exact idempotent replays, a scoped reader and a backup/recovery worker. Every backup is checked for SQLite integrity, foreign keys, complete revision history and receipt counts, then reopened for a recovery-only write and verified again. Source records must remain unaffected by recovery-copy writes. Failures stop the other workers; SQLite lock errors fail the test rather than being ignored. Routine regression skips this longer test.

Run a two-minute acceptance window in PowerShell:

```powershell
$env:RETAILOPS_SOAK_SECONDS = '120'
try {
    .venv/Scripts/python.exe -m pytest -q -s tests/business/test_soak.py
} finally {
    Remove-Item Env:RETAILOPS_SOAK_SECONDS
}
```

The duration may be 10–3600 seconds. The final JSON reports observed commits, successful exact replays, scoped read cycles and verified/restored backup counts. Writers use a 10 ms pause and the backup worker a 500 ms pause between iterations. This is a local SQLite/service contention test, not HTTP/browser throughput, a production capacity benchmark, a multi-process load test or evidence of power-loss safety. Longer operational load and live-server recovery acceptance remain separate checks. No existing application database or server is opened by this test.

### Project health evidence

Planning insights includes a Health evidence list for each visible project. Overdue milestones, task blockers, approved changes, high/critical open issues and allocations participating in capacity conflicts retain source kind, ID, revision, record update timestamp and due date where available. The timestamp describes the saved revision, not the start of a risk. Competing allocations may belong to another authorized project sharing the member; the detailed capacity conflict identifies the affected date and member. These are current-record indicators, not a calibrated risk score or historical reconstruction. Approved changes are not automatically counted as scope growth. Schedule/budget variance stays unavailable without actuals.

### Visible retail automation preview

Open Retail Operations with the seasonal demo enabled and authorized access. Daily operations now appears before the catalog summaries. The four-step workflow displays the worker heartbeat/last committed run, known stock and freshness, read-only forecast state and the review outcome. It automatically checks one lowest-stock candidate from the displayed sample when a successful current summary arrives. Existing filters still determine the candidate scope; the backend enforces store access. Historical end dates and copied-only views pause current screening.

The preview assumptions are 2 lead days, 7 review days and 0 safety units, explicitly demonstration values. Use **Review assumptions and calculation** to prefill the existing calculator, adjust the policy and calculate again. This does not place orders or record an approval. The evidence disclosure includes cutoff, model and policy version, available validation evidence and limitations. Insufficient history, missing stock and service failures are shown rather than turned into invented results. Unchanged evidence is reused only in the current page session; changed evidence triggers a new analysis.

The browser checks while the page is open; it is not a background prediction scheduler. The local simulation worker separately needs the computer running. One sampled candidate is not a catalog-wide optimizer. There is no persisted approval/outcome workflow yet. Preserve those limitations in assessment demonstrations; demonstrate observed state transitions rather than staged progress or invented business gains.

### Daily simulation worker on this laptop

Windows task `RetailOps-Simulated-Daily-Data` runs `scripts/start-retail-data.ps1` at sign-in and daily at 10:00 AM local time under the current user, with limited privileges. It resumes committed slots and checks every 60 seconds. The computer must be awake and the user signed in. Simulated sales occur during configured trading slots, not every poll. The website is a separate process.

Inspect with `Get-ScheduledTask -TaskName RetailOps-Simulated-Daily-Data`, `Get-ScheduledTaskInfo -TaskName RetailOps-Simulated-Daily-Data` and `Get-Content .retailops/live-seasonal/daily-worker.log -Tail 5`. Start with `Start-ScheduledTask -TaskName RetailOps-Simulated-Daily-Data`. Running task result 267009 means still running, not a completed failure. To discontinue generation, disable the task and stop only its verified owned worker process tree; do not stop unrelated Python processes. A virtualenv launcher and its child are one worker tree.

Preserve the pre-start backup and original imports. This service generates labelled simulated activity, not real transactions or customer labels. The generation note distinguishes an overnight caught-up schedule from a real processing backlog; the old last-event timestamp remains factual. The new summary field needs a website restart to load, while scheduled generation runs independently.


### Daily briefing (24 November 2026)

Use `/models` for the single daily home. Legacy `/assistant` and `/dashboard` entry URLs redirect there. Sign-in with email lands there automatically; local demo access uses the launcher's eight-hour token. The active launch log is `.retailops/assessment-expanded-v1/briefing-server-20261124.log`; keep it local and uncommitted.

The home report reads yesterday in Asia/Kolkata, with separate authorized retail and planning sections. No retail access does not prevent authorized planning reporting. Planning lists up to 100 task/project/milestone revisions; current access and existing history permissions apply. It never interprets absence of revisions as absence of work. EMPLOYEE revision history remains restricted. Per-row source labels distinguish simulated, copied-unverified and operational records.

Questions are local evidence lookup/calculation, not unrestricted LLM responses. Each request carries only a question and report fingerprint; the server reconstructs authorized facts. A changed report or day returns 409: refresh before asking again. No report or conversation is persisted, and answers do not create orders, approvals or task changes. Reports use separate database snapshots, not an atomic combined transaction. Frozen ML research remains under Technical evidence.

Checks: `node tests/live_demo/briefing.test.cjs`; `.venv/Scripts/python.exe -m pytest tests/business/test_work_briefing.py tests/live_demo/test_home_briefing.py tests/live_demo/test_briefing.py -q`. Browser evidence for the current page is local in `.retailops/briefing-ui-check`.

## Persistent replenishment decisions — 25 November 2026

This section supersedes the earlier preview-only limitation: the calculator now offers **Review as a saved decision**, followed by a reason and **Save recommendation**. The server recalculates the snapshot at save time; it does not trust browser quantities or forecast evidence. Missing stock/history prevents a proposal and explains the missing input. On Retail Operations, **Replenishment decisions** pages through saved actions, with original evidence, current revision, owner, history and outcome. See the 29 November pagination section below. ADMIN or store-scoped STORE_MANAGER can review; ANALYST can read authorized actions. HR roles cannot access retail decisions. Owners must be active ADMIN/STORE_MANAGER grants with the appropriate store access. The email allowlist remains HR_ADMIN; use a separately authorized terminal manager session for the retail demonstration.

Proposed actions can be approved with an explicit quantity and optional eligible owner, or rejected. Approved actions may be assigned and marked complete. Every change records reason, actor, time and revision. A retry keeps its operation ID and returns the original receipt; changing its content conflicts. Concurrent stale edits return 409: refresh before another review. A saved approval/completion never purchases goods, writes stock or creates a sale. Current views and immutable historical payloads share the same transaction as the receipt.

**Link delivery** accepts one existing, explicitly simulated delivery event ID for the same store/SKU, occurring from approval (inclusive) until the observation window ends (exclusive). A delivery cannot be reused by another action or silently replaced. The window closes at Asia/Kolkata midnight after the approval date plus lead days plus review days; its exact timestamp is stored. This is a declared observation policy, not a learned delay model. Completion is a manager's recorded status. **Evaluate** requires completion; before the window closes or without linked delivery evidence, received/remaining stay unknown and the outcome is pending.

At or after that boundary, only the linked delivery and explicitly linked adjustment/reversal records determine received units. Example synthetic fixture: 12 proposed, 10 approved, 8 received gives 2 remaining. Corrections retain per-record ID, kind, source, received timestamp and quantity plus a digest. Re-evaluation appends a new observation; earlier decisions/outcomes remain readable. A full correction can support an observed zero; absent evidence cannot. No stockout improvement, causal effect, profit or independent forecasting accuracy is claimed.

The following day's Home briefing includes yesterday's authorized decision revisions and links back to the action's evidence. It also supports bounded questions about those revisions, with the same report-fingerprint conflict handling. The daily report shows at most 100 revisions and states the total. The saved-decision list and revision history are now paginated; free-text decision search is not implemented. Multiple partial delivery links per action and automatic outcome evaluation are also not implemented.

### Initialize, back up and recover decision storage

All action tables live beside the immutable event ledger in the active database selected by `scripts/retail-data-config.ps1`. The server does not create them automatically. For a new existing demo database, run from the repository, choosing a previously unused local backup filename:

```powershell
$retailRoot = (Get-Location).Path
. ./scripts/retail-data-config.ps1
.venv/Scripts/python.exe -m app.live_demo backup --database $retailDatabase --output .retailops/assessment-expanded-v1/before-actions-owner-copy.db
.venv/Scripts/python.exe -m app.live_demo init-actions --database $retailDatabase
```

The migration is additive/idempotent and preserves ledger/projection rows. It creates current actions, immutable history, retry receipts and exclusive delivery links. Check backup command success and SQLite `integrity_check`/`foreign_key_check` before treating a backup as verified. Keep credentials and these databases local. On 25 November, `.retailops/assessment-expanded-v1/before-decisions-20261125.db` was created before migration. All **83,070 existing ledger IDs/digests** matched afterward; integrity was OK, foreign-key violations zero and all four action tables empty. No assessment decisions were staged in the active dataset.

For recovery, first inspect and stop only the owned server and worker using the affected database. Preserve the current file and its WAL/SHM sidecars as one recovery set; never overwrite a live SQLite file. Open a verified consistent backup under a NEW recovery filename, validate integrity, foreign keys, action/history/receipt counts and ledger hashes, and point the shared data configuration to that file. A pre-migration backup needs `init-actions`; a post-migration backup already contains the complete action state. Restore the whole database, never just action tables without their linked ledger or receipts. Restart the inspected server/worker and verify scoped reads plus an exact retry on an isolated copy before resuming writes. Restoring an earlier backup loses later decisions and receipts from the active view; retain the newer recovery set for reconciliation. No destructive restore was performed in this session.

### Launch and reproducible verification

- Normal local website: `powershell -NoProfile -File scripts/start-retail-website.ps1`, then `http://127.0.0.1:8003/models`. It inspects port 8003 and uses the shared active database/planning database. Current private token log: `.retailops/assessment-expanded-v1/decisions-server-20261125.log`; never publish it. Restart changes the eight-hour token.
- Optional email server: `powershell -NoProfile -File scripts/start-retail-email.ps1`, then `http://127.0.0.1:8004/login`. Follow `docs/phase3/EMAIL_LOGIN.md` for the owner's masked credential flow. No live mail has been sent or verified by this implementation session.
- Backend decision acceptance: `.venv/Scripts/python.exe -m pytest tests/live_demo/test_actions.py -q -o faulthandler_timeout=30`. Uses declared synthetic fixtures and fake server time; it does not populate the active assessment database.
- Focused flow: `.venv/Scripts/python.exe -m pytest tests/live_demo/test_actions.py tests/phase3/test_email_auth.py tests/live_demo/test_email_launch.py tests/live_demo/test_home_briefing.py tests/live_demo/test_replenishment.py -q -o faulthandler_timeout=30`.
- Frontend behavior: `node tests/live_demo/decisions.test.cjs`, `node tests/phase3/session-expiry.test.cjs`, plus briefing, replenishment, refresh and retail-flow suites. These are controlled DOM/API tests, not rendered browser acceptance.
- Full regression: `.venv/Scripts/python.exe -m pytest -q -o faulthandler_timeout=45`. The opt-in sustained planning soak remains separate.

The fake-inbox HR flow, retail manager API journey, duplicate receipt, concurrent conflict, next-day report, linked delivery/outcome, correction history, fresh-process restored snapshot and missing-evidence cases are automated. Desktop/mobile keyboard and expired-session rendering for the new decision UI remain unverified because the enabled browser tool exposes no available browser. Current-session expiry and stale-response handling have Node behavior tests. The older 24 November briefing screenshots do not validate this new UI. An owner-requested receipt in a real Gmail inbox remains a separate human-dependent check.

## Forecast version review — 26 November 2026

The scoped release workflow is described in **MODEL_LIFECYCLE.md**. It adds model capture/evaluation/approval, explicit activation, retirement, rollback and return-to-baseline controls to the existing retail workspace. It applies only to simulated store/SKU/horizon replenishment. Other model tasks and generic aggregate chat forecasts retain their existing behavior. Ordinary retail approvals do not grant model-management permission; release changes require ADMIN.

Use `init-models` only after a consistent backup. Missing release storage keeps forecasting on the labelled baseline fallback; startup never creates it automatically. Do not manually edit active-pointer rows or fabricate approval records. The stored source/code hashes, immutable evaluation, history and receipt are part of the recovery unit. Engine/Python compatibility is checked on use. Restart after changing implementation files; an old process refuses to capture evidence for code it has not loaded. A version that no longer passes compatibility must be replaced with a newly evaluated candidate or the ordinary fallback.

Daily operations now remains before saved decisions and the collapsed Forecast versions section in DOM order. The calculator's **Review forecast version** handoff captures a fresh server evaluation after an administrator supplies a reason. Review, activation and rollback remain separate actions. Server authorization, candidate revision and deployment revision are rechecked for each request. Version pages show 25 records and provide previous/next navigation; the earlier saved-decision list limit remains unchanged.

The new Node suite covers role controls, operation reuse after a failed response, candidate/deployment conflicts, pagination refresh races, draft replacement and disconnect. Browser automation again exposed no available browser on 26 November, so desktop/mobile/keyboard rendering remains a separate acceptance gap. No paid service, remote data transfer or live email is required for this workflow.

Latest website restart: 27 November, port 8003; private temporary-token log `.retailops/assessment-expanded-v1/models-server-20261127.log`. Previous launch tokens are no longer current. No model is active by default.


## Saved shopper history and review recovery — 28 November 2026

See [SHOPPER_HISTORY.md](SHOPPER_HISTORY.md) for the explicit `init-shoppers` migration, exact source/identity contract, closed-day snapshots, role/store checks, reasoned review and observation-window semantics. It uses the shared active local database and leaves sales/stock untouched. Back up consistently before migration; initialize no data automatically. The website preview remains read-only until Save this history is explicitly used. No anonymous sales are converted into invented shopper profiles. Approval never sends outreach. Preserve current database and its later history before any restore. Daily Home includes authorized shopper-review changes, with bounded evidence questions. Browser acceptance remains pending. Approved local shopper inference is documented in SHOPPER_MODELS.md; independent model validation remains open.


## Shopper model release, inference and later labels — 28 November 2026

See [SHOPPER_MODELS.md](SHOPPER_MODELS.md) for frozen evaluation protocols, unopened-final-label protection, ADMIN approval/activation/rollback, scoped saved batches, labelled rule fallback and immutable later outcome checks. Use explicit `init-shopper-models` after `init-shoppers` and a consistent backup. No identity, approval or active model is seeded. Recover source imports, snapshots, model artifacts, opened-test reservations, deployment state, predictions, observations and receipts together. Runtime source/Python/library changes require restart and may invalidate old active artifacts; never weaken the compatibility check. The same retail workspace and next-day Home report expose the pipeline. Evaluation and inference are local synchronous requests, not scheduled customer ingestion or a distributed serving service.


Verified local state, 28 November: `init-shopper-models` completed after the consistent `before-shopper-models-20261128.db` backup, preserving all 83,488 existing ledger records and prior shopper tables. Model and batch tables start empty. Current website listener: `http://127.0.0.1:8003/models`; latest private eight-hour token log: `.retailops/assessment-expanded-v1/shopper-models-server-20261128.log`. Earlier launch tokens are obsolete. The daily worker was preserved. Never copy token logs into reports or Git.

Reproduce shopper-model checks with `.venv/Scripts/python.exe -m pytest tests/ml/test_shopper_models.py tests/ml/test_shopper_history.py tests/live_demo/test_home_briefing.py -q -o faulthandler_timeout=60`, and `node tests/phase3/shopper-models.test.cjs` plus the shopper-history and briefing Node suites. The latest full run was 430 passed / one optional soak skipped; controlled fixtures do not populate active shopper history. Live smoke verifies empty authorized registries, Home integration and asset availability, not a real customer model or rendered UI acceptance.


## Revisit older decisions and revisions — 29 November 2026

Saved decisions are served in pages of 25, newest proposals first, with Previous/Next controls and an authorized total. Refresh starts a fresh first page. A page response includes a proposal watermark (`snapshot`); following pages retain it so new proposals cannot shift offsets, duplicate rows or make older decisions disappear while browsing. Status, assignment and outcome revisions on existing decisions remain current. This is a stable set of proposal IDs, not an archived historical view. A newly saved recommendation opens a fresh first page when the user is still in that view; it does not replace a newer page/detail opened while the save was pending.

Home links and each **Open decision** link resolve the exact authorized decision via `/api/demo/actions/{id}` regardless of its age or page. A denied/missing link clears earlier private content and shows the error. **Back to decisions** restores the fresh list. **Load decision history** shows 25 immutable revisions per page, oldest first, with Previous/Next revisions. Current decision revisions and earlier outcome observations remain separate. Reloading the first history page includes its latest total. Browser navigation, refreshed lists and changed history pages invalidate older pending responses; disconnect removes the hash listener. A stale mutation still requires refresh, and an unchanged retry retains its original operation ID.

HTTP contracts: `GET /api/demo/actions?offset=0&limit=25&snapshot=...`, `GET /api/demo/actions/{id}`, and `GET /api/demo/actions/{id}/history?offset=0&limit=25`. Page limit is 1–100, offset 0–2,147,483,647 and the optional watermark is a nonnegative JavaScript-safe integer. Lists filter authorized stores in SQL before count/limit; direct reads recheck the same ADMIN/STORE_MANAGER/ANALYST boundary and store scope. All three responses use `Cache-Control: no-store`. No schema migration or seeded decisions are required. The private ledger and daily worker are unchanged by paging.

The Home report remains bounded to 100 yesterday revisions with a stated total and **Browse all saved decisions** link; this link shows current decisions across days. It is not a complete archived yesterday report or a date-filtered decision search. Retail source copy now comes from the authorized options response, preserving simulated/copied-unverified labels instead of hardcoding the old dataset name.


Verification checkpoint: 432 Python tests passed, one optional soak skipped; 24 focused action/Home/fake-email/replenishment tests and 15 Node test files passed. Reproduce with `python -m pytest tests/live_demo/test_actions.py tests/live_demo/test_home_briefing.py -q` in the project virtualenv and `node tests/live_demo/decisions.test.cjs`. The early 29 November website token log was `.retailops/assessment-expanded-v1/decisions-pages-server-20261129.log`; inspect current processes before relying on that launch, and never publish token logs. The worker was found terminated during acceptance, with Task Scheduler result 3221225786 and no established cause. It was recovered through the existing scheduled task after verifying no duplicate; Running/caught_up was observed. The later wake again had one worker tree but no website. This is recovery evidence, not uninterrupted-service assurance. No schema/data migration was needed for pagination.

29 November afternoon: inspected the running worker and absent website, confirmed port 8003 free, and started one owned website using the shared configuration. Authorized decision paging, daily summary and Home returned 200; summary reported worker running/caught_up. Latest private temporary-token log: `.retailops/assessment-expanded-v1/decisions-pages-server-20261129-afternoon.log`. Earlier launch tokens are obsolete. Sanitized evidence: `.retailops/next-milestone/decision-pagination-afternoon-smoke-20261129.json`. No worker restart was needed on this wake.
