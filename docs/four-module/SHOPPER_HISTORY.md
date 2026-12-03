# Saved shopper history and reviewed follow-up

This is an additive local implementation of the next milestone's shopper-history foundation. It reuses the existing RFM definitions in `SHOPPER_SEGMENTS.md`. It does not manufacture customer identities for anonymous sales, activate a churn classifier, send messages, give discounts or change the sales/inventory ledger. The new SHOPPER_MODELS.md adapter also connects saved history to explicit model approval, durable prediction batches and later proxy-label observations; the standalone CLI remains available. No independent accuracy or retention uplift is claimed.

## Use the existing retail workspace

1. Sign in with ADMIN, MANAGEMENT or STORE_MANAGER access. Non-admin access requires the declared store in the server-owned grant. HR, analysts and employee-only grants cannot read or save these shopper records.
2. In Retail, preview a supplied shopper JSON file. Use verified stable IDs for operational data; explicitly simulated histories must retain `source: simulated`. `docs/four-module/shopper-input.example.json` is a synthetic schema example, not current operational evidence.
3. Choose **Save this history**, supply an import reason, and save. Optional complete-coverage dates are an explicit human assertion about the entire store/currency/source scope. Leave both blank when completeness is unknown. Both dates must be present together, ordered and no later than the completed-day snapshot cutoff.
4. Open **Saved shopper history and reviews**. Browse dated snapshots and their private, paginated assignments. Download a private saved snapshot only to trusted local storage. Open a saved snapshot to create a later dated snapshot from already saved history using its rules; import newer history first if its revision changed.
5. Propose a shopper review with a reason and observation horizon. A reviewer separately approves or rejects it. Approval requires explicit identity/history verification and an eligible current management owner.
6. The assigned owner or ADMIN records manual completion. The observation period starts on the next Asia/Kolkata business day, for 1–90 days. Completion attests to the described manual review; it does not prove outreach happened.
7. Choose **Observe follow-up purchases** after the period closes. Without the latest import's explicit complete coverage for the entire period, orders and monetary values remain null/pending. With mature, declared coverage, genuinely empty evidence gives zero. Purchase/refund records within the period give observed orders and net minor-unit amounts. Refunds occurring after the period are excluded. Later-ingested records may revise the observation; every prior revision remains readable.
8. The following day's Home report includes authorized shopper-review revisions. Questions mentioning shoppers, customers or retention retrieve those bounded records. A changed report fingerprint requires refresh. These observations are not a randomized comparison and cannot establish a causal retention effect.

No extra dashboard was created. The black/silver retail surface retains its supplied-file preview and adds persistence/review detail in the same workspace. Disconnect and navigation invalidate pending private results. Exact request retries keep the same operation ID; a changed request uses a new one. Revision conflicts disable the stale form: reopen it from its snapshot/file before retrying. Lists, snapshot assignments and review history are paginated; default 25, maximum API page size 100.

## Storage and provenance

The active assessment database is configured in `scripts/retail-data-config.ps1`. An explicit version-1 migration creates only `shopper_*` tables. Importing is a single transaction containing the scope revision, import provenance, new supplied identities/events, the RFM snapshot and an actor-scoped idempotence receipt. Approval/completion/evaluation writes the current review, immutable revision and receipt together. A failure rolls back the entire operation.

Scopes are the exact tuple of store, currency and source. IDs are unique within a scope. No currency conversion, cross-store identity merge or client-supplied role is accepted. Reimported identical rows are counted as duplicates. Changed content under an existing ID returns 409 and overwrites nothing. Orders must have one aggregated sale, refunds must reference that order and shopper, and cumulative refunds cannot exceed the sale. The merged history is validated, including records beyond the requested snapshot cutoff. Omitting old customers/events never deletes them. This append-only ingestion contract does not yet support correcting an erroneously imported identity, sale or refund; resolve the source and review recovery rather than editing tables ad hoc.

Inputs are limited to 10 MB per request and 100,000 customers/events each per scope. Saved snapshots are limited to 10 MB. Website monetary amounts, rule thresholds, snapshot totals and observed net amounts must fit exact JavaScript integers; they are never silently rounded. Cutoffs must be completed business days before today. Future `known_on` records are rejected. The supplied business-calendar `known_on` date remains separate from the server-recorded `imported_at` timestamp. Historical imports and derived snapshots are explicitly retrospective; a declared earlier known date is not proof of real historical availability.

Snapshots retain rule/input hashes, cutoff, source, scope/import revision, actor, reason, actual creation time and import references. Comparable snapshots use the same scope, history start and rules with a strictly later cutoff. Group transitions can reflect late data and roster additions, not only behavior. Source data, imports, snapshots, receipts and review revisions have update/delete-blocking triggers. Checksums protect against accidental corruption, not malicious access by a privileged database operator.

Coverage is a human declaration, not a proven property of the data. The **latest** import declaration supersedes the earlier one; an incomplete later import cannot silently inherit an old completeness assertion. Observations preserve coverage-import ID, scope revision, source, event IDs/hash and observation time. Old zero or pending observations remain in revision history after newer evidence arrives.

## Initialize, back up and recover

Run from the repository using its local virtualenv. Backups can contain private shopper IDs; keep them local and outside Git. Choose a new backup filename. Do not run initialization against original datasets or the recovery-only seasonal database.

```powershell
.venv/Scripts/python.exe -m app.live_demo backup --database .retailops/assessment-expanded-v1/retailops.db --output .retailops/assessment-expanded-v1/before-shoppers-NEW.db
.venv/Scripts/python.exe -m app.live_demo init-shoppers --database .retailops/assessment-expanded-v1/retailops.db
```

Initialization is explicit and repeatable; it inserts no identities, purchase history, approvals or observations. Start/restart only the identified owned website after checking the port/process tree. The ordinary daily simulation worker is separate and does not import customer identities. Local generation still requires the laptop awake and the signed-in user.

Use SQLite's online backup (the CLI above), not a raw copy of a live WAL database. To rehearse restore, open the backup in a fresh process, check integrity and foreign keys, and read authorized snapshots and review histories. For an actual rollback: stop the identified website and daily task/worker; take a new consistent backup of the current database; preserve all current files and any WAL/SHM files as one stopped database set; point the shared configuration to a verified recovered copy; then restart one worker/server tree and verify all existing features. A pre-migration backup lacks any shopper records imported later. Do not discard them or overwrite the current database without explicitly assessing that loss. Prefer restoring a later complete backup when retaining shopper history is required.

No automatic migration runs at server startup. Without initialization, lists report `configured: false` and writes return an actionable 503. Busy database failures return a sanitized 503; retry an unchanged request with the same operation ID. Missing server configuration does not redirect imports into another database.

## Acceptance and remaining limits

Automated checks cover HTTP roles/scope, import deduplication and conflicts, atomic failures, closed cutoffs, late evidence, exact numbers, refund grain, saved-snapshot immutability, pagination, concurrent/idempotent review, revoked owners, completion, pending/zero/revised outcomes, next-day briefing, private export and fresh-process backup restoration. Node checks exercise stale refresh/page/draft/disconnect responses and retry IDs; they are not rendered-browser acceptance.

Remaining: authenticated desktop/mobile/keyboard rendering acceptance; reviewed source-correction workflows; scheduled shopper ingestion/snapshotting; independently validated shopper serving and degradation monitoring with genuine later labels (the local approval/batch/observation adapter is now in SHOPPER_MODELS.md); retention experiments with valid causal design. Real Gmail receipt remains a separate owner-requested check. This foundation does not close the Four Module or Next Milestone PDFs in full.
