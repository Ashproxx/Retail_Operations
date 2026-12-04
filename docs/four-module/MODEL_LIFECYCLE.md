# Forecast release lifecycle (simulation adapter)

The release controls live under **Retail Operations → Forecast versions**. Start from the replenishment calculator's **Review forecast version** button. They use the existing baseline implementations and registry fingerprint helper. This first adapter applies only to simulated replenishment forecasts for one exact store, SKU and horizon. Aggregate chat forecasts, shopper models and frozen research reports are outside this activation scope.

## Evidence and state

An administrator captures a fresh server-computed evaluation. Browser input supplies only the existing stock-policy parameters, an operation ID and review reason. The snapshot retains contiguous observed daily units, source/ledger/series hashes, cutoff, feature definitions, deterministic model configuration, Python version, code fingerprint, selected family, chronological selection/calibration/holdout blocks and metrics. It is a data-only baseline recipe and evaluation, not an executable pickle or cloud model. Its saved history can reproduce the original fit; serving refits the approved family on the current request's eligible observations.

The states are candidate → evaluated → approved → active → retired. Evaluated candidates can instead be rejected. Capturing and evaluating do not approve or activate. Evaluation checks horizon evidence, finite nonnegative MAE, interval evaluation availability, calibration-before-holdout ordering, matching scope, artifact integrity and implementation compatibility. These are engineering completeness checks, not proof of forecast improvement, independent accuracy or a business-specific performance threshold. Short history cannot pass approval. WAPE remains unavailable when its denominator is zero.

ADMIN may change releases. Scoped ANALYST/STORE_MANAGER can read their stores; HR cannot read these retail records. A human uses the authenticated review controls and supplies a reason for approval, activation, rollback or fallback. Review does not imply that a second independent reviewer was involved. Actor, reason, command, time, candidate revision and immutable artifact are retained. Current state, history, the deployment pointer and retry receipt commit together. A unique index permits only one active candidate per scope. A stale candidate or deployment revision returns 409. Identical retries return their original receipt; changed request content under the same operation ID conflicts.

Activating a new approved version retires the previous one atomically. Rollback can restore a previously active retired version only when its evidence and code still pass. **Return to baseline fallback** retires the active version and clears the deployment pointer without deleting history. Rollback/fallback never edits inventory, sales, purchase orders or previous replenishment decisions. New saved replenishment decisions include the release reference that produced their forecast.

## Serving, monitoring and compatibility

A release fixes the forecast family (naive, weekly seasonal-naive, seven-day moving average or SBA with alpha 0.1). New holdout values do not reselect that family. The current engine still reports its chronological diagnostics; those are separate from the immutable evaluation the reviewer approved. Every response includes engine version, time, cutoff, series hash, candidate/artifact reference and deployment revision. Only completed generated days are used; copied observations and genuine gaps retain the existing exclusion rules.

The compatibility fingerprint covers the implementing Python files and Python version. Capture refuses when those files changed since process import; restart after code changes. Missing/corrupt/incompatible active artifacts produce a labelled ordinary baseline fallback. They are never deserialized as executable code. Changes to the implementation may make an old version ineligible for rollback; use fallback or a newly evaluated candidate. Checksums detect changes, not malicious replacement of a trusted local database.

For an active release, the existing input-drift helper compares its saved aggregate reference series with the latest seven eligible values. It is a heuristic mean-shift warning, not calibrated performance degradation. Actual degradation requires later ground truth. It does not schedule retraining or promote a candidate. No real-world performance is claimed from this simulated source.

## Explicit initialization and recovery

From the repository root, inspect the shared database path and current processes. Choose a new backup filename; the CLI refuses to overwrite an existing destination.

```powershell
$retailRoot = (Get-Location).Path
. ./scripts/retail-data-config.ps1
.venv/Scripts/python.exe -m app.live_demo backup --database $retailDatabase --output .retailops/assessment-expanded-v1/before-models-owner-copy.db
.venv/Scripts/python.exe -m app.live_demo init-models --database $retailDatabase
```

The version-1 schema is additive and idempotent. It does not create a candidate or active version. There is no implicit startup migration. Restart only the inspected owned web server to load routes; the worker is separate. An unconfigured registry leaves ordinary replenishment available with a baseline fallback.

Use a consistent SQLite backup of the entire database for recovery, including release history/receipts/deployment pointers and the ledger referenced by evaluations. Follow RUNBOOK.md's stop/preserve/restore-to-new-file procedure; do not copy over a running database or restore only the active pointer. Verify integrity, foreign keys, the scoped active version, history and an identical retry on an isolated recovered copy before resuming writes. Preserve more recent files for reconciliation. A pre-migration backup requires explicit initialization and has no release records to recover.

## Reproducible checks and limits

```powershell
.venv/Scripts/python.exe -m pytest tests/ml/test_lifecycle.py tests/ml/test_operational_forecast.py tests/live_demo/test_replenishment.py tests/live_demo/test_actions.py -q -o faulthandler_timeout=30
node tests/live_demo/model-releases.test.cjs
```

Tests use declared simulated histories, temporary databases, fixture grants and server time. They cover the release transition path, invalid approval, rejection, concurrent activation, transaction rollback, retry receipts, store/role boundaries, pagination, restored fresh-process resolution, immutable history, code/artifact fallback, current inference provenance and later-label invariance. No administrator's approval is manufactured in the active assessment database.

Still outside this adapter: cross-model task registries, persistent shopper models, a batch-inference job API, per-prediction durable input/output logs beyond audit metadata and saved decision snapshots, measured post-release degradation, automatic retraining scheduling, independent benchmarking and browser/mobile acceptance. This is a working scoped release workflow, not completion of all Production ML requirements in the Four Module PDF. Local operation still requires the laptop and relevant processes running.
