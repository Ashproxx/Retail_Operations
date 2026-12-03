# Persistent seasonal demo

This is an opt-in local demonstration. Every generated sale, inventory movement and employee is simulated. Copied sales retain `copied-unverified` provenance; they are not verified real observations. Never use these records to claim real-world model accuracy or make employment decisions.

Run commands from the repository root with the existing virtual environment. The original database is opened read-only and copied through SQLite's backup API into memory; only catalog, stores and sales are imported. Credentials, sessions and staff are not copied. Use a new destination path. The source database and the ordinary launcher are unchanged.

`docs/live-demo/.env.example` contains optional non-secret web settings. Merge only the desired settings into your local `.env`; do not overwrite existing credentials or commit that local file. Database and worker options remain explicit command arguments.

## Initialize and build history

```powershell
.venv/Scripts/python.exe -m app.live_demo init --database .retailops/live-seasonal/retailops.db --source .retailops/phase3/retailops.db --months 24
.venv/Scripts/python.exe -m app.live_demo backfill --database .retailops/live-seasonal/retailops.db --max-slots 100
.venv/Scripts/python.exe -m app.live_demo status --database .retailops/live-seasonal/retailops.db
```

Omit `--months 24` for the seven-day quick start. Omit `--source` to use one explicitly fictional store and product. Backfill defaults to completed days through yesterday in Asia/Kolkata; `--intraday` permits only elapsed hourly slots today. `--through YYYY-MM-DD` bounds a historical run. No events are generated within the imported sales date range. Gaps there remain unknown rather than invented zero sales. Each atomic slot saves its checkpoint with sales and inventory; restarting resumes from the saved slot. Concurrent workers serialize writes and cannot duplicate a checkpoint.

## Keep the demonstration running

Run the web server and worker in separate terminals after initialization/backfill:

```powershell
.venv/Scripts/python.exe -m app.live_demo launch --database .retailops/live-seasonal/retailops.db --port 8003
.venv/Scripts/python.exe -m app.live_demo worker --database .retailops/live-seasonal/retailops.db --intraday --interval 30 --max-slots 100
```

Open `http://127.0.0.1:8003/models` and enter the eight-hour token printed in the server terminal. Keep the token private. Scoped roles require, for example, `--role STORE_MANAGER --stores DEMO1`; HR roles expose staff only according to existing role permissions. This launcher is localhost-only, does not send email and does not change the normal authentication setup.

Daily operations is added to the existing retail, models, datasets and employee pages. It shows source labels, freshness, filters, daily/monthly totals and inventory from signed movements. Today is compared with yesterday through the same local time. Missing opening balances stay unknown. Only the generated store/product subset has simulated stock; copied sales do not establish historical inventory. HR views distinguish planned shifts from recorded attendance. Exports contain the displayed authorized page; use the API cursor to request subsequent pages. The ledger's arrival cutoff supports historical knowledge snapshots.

In demo mode the home/datasets cards show available units by category and current recorded attendance. Inventory rows are store/SKU balances, including unknown balances. Current staff details and attendance counts require ADMIN/HR_ADMIN/HR_USER; scoped HR users see only their stores. These cards refresh every 30 seconds, retain the selected page, and reject late responses after navigation/disconnect. The ordinary non-demo catalog/snapshot view remains unchanged.

The worker wakes every 30 seconds but generates hourly slots, not continuous real sales. Stopping it retains history. The website marks a stopped/stale worker. Local generation cannot continue while the laptop is off. A production host would need a persistent disk and a separately supervised worker; no hosting has been deployed.

## Configuration and seasonal assumptions

`app/live_demo/seasonal.json` is the sample configuration. Copy it to a new local JSON file and pass `--config <file>` during initialization. Its validated configuration, seed, scenario and version are saved in the database. Editing the JSON afterward does not change an existing scenario; initialize a separate database for different assumptions. Do not overwrite an existing scenario to retune history.

Monthly weights use actual catalog categories; unconfigured categories have a neutral factor. Weekday, explicitly dated calendar events, promotion and bounded trend factors combine under a cap. Demand uses seeded dispersion and is limited by stock; unavailable demand is recorded separately, not as fulfilled sales. Replenishments arrive after a configured lead time. Returns reference original sales, and damaged returns do not replenish available stock. Staff identities and weekly rest days are synthetic.

No festival dates are claimed as verified. The supplied calendar is empty and the UI warns about missing years. Optional event entries need explicit start/end dates, category factors, region and provenance (for example `manually supplied demo assumption`); they are never automatically repeated in future years. These factors are simulation assumptions, not estimated causal effects.

## Imports, corrections and recovery

```powershell
.venv/Scripts/python.exe -m app.live_demo import --database .retailops/live-seasonal/retailops.db --file local-events.json
.venv/Scripts/python.exe -m app.live_demo correct --database .retailops/live-seasonal/retailops.db --event EVENT_ID --reason 'Operator correction' --actor local-operator --replacement-units 2
.venv/Scripts/python.exe -m app.live_demo backup --database .retailops/live-seasonal/retailops.db --output .retailops/backups/seasonal-new.db
```

JSON imports are limited to 5 MB and 5,000 event objects. Each needs a stable `identity`, `store`, `sku`, `kind`, integer `quantity`, aware ISO `at`, and appropriate integer money/stock fields. Money is paise, discount basis points. Example opening record for the no-source quick start:

```json
[{"identity":"opening-demo-1","store":"DEMO1","sku":"DEMO-SKU","kind":"opening","quantity":30,"stock":30,"at":"2026-01-01T10:00:00+05:30"}]
```

Import before the generator establishes that product's opening balance; a second opening is rejected. Imported event provenance is server-owned `simulated-json-import`. Identical identities/payloads replay without new facts; changed payloads conflict and roll back the batch. Failed runs remain in operator history. Never use private staff data in this demo import.

Corrections retain the original sale, append one linked reversal and optionally a replacement, and require a reason and actor. The ADMIN API records the authenticated actor. A sale with dependent returns cannot be silently reversed. Completed ledger rows cannot be updated or deleted. A hard process crash leaves committed slots intact; a later run marks unfinished runs older than one hour interrupted.

Backup uses SQLite's consistent backup API and refuses to overwrite an existing output. To restore, stop the server and worker, keep the current database for investigation, copy the chosen backup to a **new** path, then pass that path to status/launch/worker. Do not copy a live database file directly or overwrite source data. On an older development database that lacks website tables, stop the worker before first launch so additive startup schema creation can finish; newly initialized databases include the observation table before generation starts.

## Hosted worker example (not deployed)

On a host with persistent `/srv/retailops-data`, run the same worker under the host's process supervisor, with restart-on-failure, from the project directory:

```text
/srv/retailops/.venv/bin/python -m app.live_demo worker --database /srv/retailops-data/seasonal.db --intraday --interval 30 --max-slots 100
```

Initialize the persistent database once before enabling the service. Keep the web process on the same host/disk for SQLite, configure authenticated HTTPS separately, restrict file permissions, and retain consistent backups. This is a deployment example, not a claim that a service is installed or running.

## Dataset quality and coverage report

Run a local, read-only check of the last 30 completed Asia/Kolkata days:

```powershell
.venv/Scripts/python.exe -m app.live_demo quality --database .retailops/live-seasonal/retailops.db
```

The JSON report separates checkpoint completeness from dataset usefulness. It shows expected/committed generation slots, per-day gaps, source/kind event counts, generated store/SKU coverage, observed pairs without opening inventory, and categories using neutral monthly factors. Missing, copied-unverified and out-of-window daily sales remain null; a complete generated day with no sale records is zero. Today is excluded because it is partial. Sale quantities are gross recorded sales, not net returns or unconstrained demand. Counts are computed in one database read snapshot with received/committed time cutoffs.

A complete simulation window is not a claim of realistic customers, verified imported data or independent ML accuracy. In the existing database the generated subset is much smaller than the imported catalog; copied sales alone cannot establish inventory. Expand coverage through a separately initialized, explicitly labelled candidate scenario and review its quality before switching the website; do not rewrite existing opening balances or historical factor explanations merely to improve a completeness percentage.

The laptop's `RetailOps-Simulated-Daily-Data` task also has a five-minute repeating restart trigger, in addition to sign-in and daily triggers. Its IgnoreNew policy and launcher mutex retain one worker. This recovers on a later trigger if the worker was terminated and immediate retries were exhausted; it cannot operate while the computer is off or the interactive user is signed out. To stop generation intentionally, disable the task before stopping its worker.


## Expanded assessment candidate (23 November 2026)

`app/live_demo/assessment-expanded.json` defines an isolated, explicitly simulated scenario: seed 2026, start 1 October 2026, four stores and 24 products per store. Category-round-robin selection yields four products per category per store (six categories). Existing seasonal assumptions are retained; Jeans/Shirts still use neutral monthly factors and festival dates remain absent.

The local candidate is `.retailops/assessment-expanded-v1/retailops.db`. It was initialized from the preserved phase3 database and backfilled through 22 November. It was activated for the website and scheduled worker on 23 November 2026 at the user's request. Do not silently change one process without the other, overwrite the existing ledger, or point two workers at the same scenario.

Read-only inspection:

```powershell
.venv/Scripts/python.exe -m app.live_demo quality --database .retailops/assessment-expanded-v1/retailops.db
```

Local acceptance evidence is in `.retailops/assessment-expanded-v1/acceptance-20261123.json`; the original source hash is in `source.sha256` beside it. All 530 slots over 53 completed days are present; 96 pairs have opening inventory, while 1,604 of the 1,700 observed pairs still do not. The 75,000 copied-unverified records retain their ID/digest hash. SQLite integrity, foreign keys, timestamp-grouped nonnegative balances and signed sales-projection totals passed. A repeated completed backfill returned zero slots/events.

This candidate broadens category coverage, not independent validation. It contains 6,736 generated sale lines, 547 returns, 164 damaged returns, 140 deliveries and 96 openings. Historical generation was performed retrospectively on 23 November, not observed live on each historical day. Replenishment succeeds with 53 completed days; horizon evaluation can still fall back when history is too short. Activation and authenticated HTTP checks are complete as recorded below; full browser interaction and recovery acceptance remain pending.


## Active dataset and local launch — 23 November 2026

The expanded scenario is now active. `scripts/retail-data-config.ps1` is the shared database path for `start-retail-data.ps1` and `start-retail-website.ps1`. The Windows task keeps its existing triggers and now uses the expanded path. Daily operations defaults to Generated simulation; the 75,000 copied-unverified historical records remain explicitly selectable, and catalog-only pairs still show unknown stock. The old seasonal ledger is retired from active serving/generation and retained for recovery, not deleted.

Start the website locally (inspect port 8003 first; the script refuses an existing listener):

```powershell
powershell.exe -NoProfile -File scripts/start-retail-website.ps1
```

The launcher prints a temporary eight-hour access token locally. Reconnect through the site's Connect dialog after a restart; never put the token in a URL or commit it. The active launch's private local log is `.retailops/assessment-expanded-v1/website-20261123-205346.log`. Planning still uses the separate `.retailops/four-module/planning.db`.

For rollback: disable and stop `RetailOps-Simulated-Daily-Data`, stop only its identified worker tree and the owned port-8003 server, change the shared config path back to `.retailops/live-seasonal/retailops.db`, then enable/start the task and start the website. Keep both databases; do not overwrite either or copy a live SQLite file. Check the authenticated summary reports running/caught_up and the intended inventory coverage. Recovery instructions are documented; a rollback drill was not performed during activation.
