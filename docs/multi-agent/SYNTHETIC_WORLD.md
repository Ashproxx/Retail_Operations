# Phase 3 synthetic apparel candidate

This generator creates a new, isolated SQLite candidate for the multi-agent PDF. It does not read retail exports, employee files, model test labels or private client data. Every record is labelled `SYNTHETIC`. It does not replace the active assessment ledger, connect to the daily worker, or expose a new dataset through the current website yet.

## One-command seed and verification

Install `requirements-dev.txt`. Privately set `RETAILOPS_WORLD_KEY` to 32 random bytes encoded as 64 hexadecimal characters; retain it to verify/decrypt the candidate. This key is independent of website credentials. Do not paste it into a shell argument or commit it.

```powershell
.venv/Scripts/python.exe -m app.data_gen seed --database .retailops/multi-agent/apparel-candidate.db --as-of 2026-12-01 --months 18 --seed 2026
.venv/Scripts/python.exe -m app.data_gen validate --database .retailops/multi-agent/apparel-candidate.db
```

An explicit as-of date fixes the demo clock. Supported history is 12–24 calendar months, including leap days. Sales cover `[start, as_of)`. The seeded data has 192 variants (four apparel categories, four styles, four sizes, three colors), three fictional retail clients, six suppliers with 144 delivery observations, 48 consultants, eight projects, 32 sprints, 256 tasks, 24 milestones, 150 support tickets, approved leave, attendance, assignments, risks, three sample agreements and four linked scenarios.

Three locations are a shared synthetic fulfilment warehouse and two multibrand stores. Each SKU belongs to one client and has one home-store daily sales series. All three locations have explicitly labelled current stock snapshots. Non-home stores have zero opening stock; warehouse snapshot stock is synthetic opening stock, **not** reconstructed warehouse movement history. Monetary `*_cents` fields represent hundredths of INR, with currency declared in the manifest.

Generation uses a fixed seed with separate per-SKU random streams. Jackets have winter seasonality, ethnic wear has festive-month seasonality, weekends differ and fixed sale windows create promotion spikes. Daily rows distinguish simulator demand, fulfilled units, unmet demand, same-day returns, receipts and closing balance. Unmet demand is known only because this is a simulator; it is not claimed to be observed real lost sales.

Synthetic employee name/email/salary values are sealed together using AES-256-GCM with per-record context and a random nonce. Public employee IDs, skills, capacity, manager relationships and onboarding state remain available for future scoped tools. No real person appears. Dates, budgets and assignments are simulated inputs; actual project cost remains null. The short attendance/leave history does not establish a complete annual leave balance or real attrition labels.

## Publication and consistency

The command refuses every existing target, including an empty existing file. It constructs a temporary database in the destination directory, applies frozen Alembic migrations, inserts the full candidate in a transaction, computes a logical content fingerprint and verifies it before atomic no-replace publication. Failure leaves the existing target unchanged. A competing writer cannot be overwritten. Interrupted temporary files may require inspecting/removing the exact abandoned `.world-seed-*.db` file; never clear the surrounding directory. Filesystems without hard-link support cannot publish this candidate with the current implementation.

The logical SHA-256 fingerprint sorts records, links and daily sales, decrypting synthetic private fields only locally for comparison. Identical options produce the same fingerprint; encrypted database bytes intentionally differ because nonces are random. This checksum detects accidental changes, not an adversarial database owner who also controls the key and checksum. It is separate from the active immutable event ledger.

Validation checks migrations, SQLite integrity, foreign keys, exact core volumes, source labels, client ownership of links, per-SKU date coverage, stock continuity, stock/demand arithmetic, current-stock agreement and completed task points against sprint totals. Four scenario checks derive evidence from stored records:

- Two fast movers end with two units each while their supplier's latest delivery observations show a lead-time spike.
- One batch has positive ending stock and no sales in the final 120 days.
- Project 1 has falling sprint completion, two assigned engineers on approved leave, and insufficient current availability. Its `available_hours_week` is a weekly-equivalent allocation for staff available on the as-of date, not a seven-day holiday-adjusted capacity forecast.
- Client 1 has 30 unresolved repeated stock-mismatch tickets with dated SLA evidence. No email is sent or automatically approved.

The final-day fast-mover stock condition is an explicitly planted simulation event whose receipt and demand arithmetic are still recorded. These cases are demonstrations and engineering test fixtures, not causal proof, human labels or independent model-accuracy evidence.

## Recorded local candidate

On 1 December 2026 the CLI created `.retailops/multi-agent/apparel-v1-20261201.db` with seed 2026 and 18 months: **548 days per SKU, 105,216 sales rows, 576 stock snapshots**. Validation reports two near-stockout SKUs, 252 dead-stock units, current project availability of 80 versus 160 allocated weekly-equivalent hours, sprint completed points `[40, 35, 25, 15]`, and 30 open Client 1 tickets. Report: `.retailops/multi-agent/world-seed-20261201.json`. Candidate fingerprint: `6ab2c40c9923945e72d3db549110c9849d37f572593a1666524ec05e248a1bd5`.

The local key file and generated database are ignored runtime artifacts. They were not committed or uploaded. Phase 4 must add scoped, allow-listed specialist readers and then verify the website/worker transition. The existing daily simulation continues independently. PostgreSQL SQL is generated through Alembic, but seeding/validation currently targets local SQLite only; PostgreSQL data loading, ongoing daily extension, returns after sale date, stock transfers and purchasing reconciliation are future integration work.


Verification: final full Python regression 475 passed / 3 skipped; focused platform/foundation 63 passed / 2 PostgreSQL skips on both Python 3.11 and 3.12. Tests cover deterministic logical output, leap-year history, observed seasonal differences, reference/stock consistency, encrypted field storage, wrong-key rejection, tamper detection, SQL constraint rejection and preservation of existing files. Read `world-validation-20261201.json` for the separate fresh-process validation report.
