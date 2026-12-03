# Phase 4 inventory specialist checkpoint

`POST /api/specialists/inventory` is an opt-in read-only API inside the existing application. It reuses existing password/email/bearer authentication and the application audit path. It does not activate the synthetic candidate in the website, replace its daily ledger, call an LLM, or execute purchases/stock changes. Employee/Project calculation tools are now implemented alongside it; see [operations specialists](OPERATIONS_SPECIALISTS.md). The four-agent supervisor and website transition remain unfinished.

After separately validating a synthetic candidate with `python -m app.data_gen validate`, obtain its **file** SHA-256 using `Get-FileHash -Algorithm SHA256`. Set `RETAILOPS_CANDIDATE_DATABASE` and `RETAILOPS_CANDIDATE_SHA256` in trusted server configuration. The file hash differs from the generator's logical content fingerprint because employee fields use random encryption nonces. No decryption key is loaded by the inventory reader. Startup requires the current migrated schema and expected synthetic version. Missing files never create a database. SQLite opens with `mode=ro` and `query_only`; the hash is checked before every call. This detects changed snapshots, not a hostile OS administrator who controls the application and configuration. Revalidate and explicitly configure any replacement snapshot; do not silently update its pin.

The endpoint accepts exactly `client_id`, `sku_id`, `location_id` and an optional `demand_change` between -0.5 and 1.0, default 0.2. Extra fields, SQL, roles and scope injection are rejected. Example body:

```json
{"client_id":"client-1","sku_id":"sku-001","location_id":"location-2","demand_change":0.2}
```

The same role and scope checks occur inside the tool, not just the route. Roles must already have inventory, forecast and supply permissions. ADMIN can inspect the candidate globally. Other permitted roles additionally need an explicit principal-to-client entry in `RETAILOPS_CANDIDATE_CLIENT_GRANTS` and the candidate location in their authenticated `store_ids`. Legacy `S1` and candidate `location-2` are deliberately different; there is no inferred client grant or mapping. HR-only and analyst-only roles do not inherit inventory access. A wrong client/SKU/location receives the same denial. The current launchers/grants are unchanged.

Outputs are Pydantic-validated structured results with metrics, alerts, recommendations and record references for every claim. Confidence remains null because no probability calibration exists. Numerical rules are fixed and documented in metric units:

- Stock lookup from the selected client/location snapshot; missing sales return `insufficient_data` instead of zero forecasts.
- Last-28-day mean fulfilled sales forecasts 14 days; a separate fixed backtest predicts the last 14 days from their preceding 28 days. WAPE is null when total actual sales is zero; MAPE excludes zero-actual days and reports its denominator. No model retuning or promotion occurs.
- Supplier on-time fraction, defect fraction and lead variance derive from linked delivery observations. The latest four observed lead times inform reorder calculation. Shared supplier evidence is labelled as such, not represented as client-specific delivery performance.
- Safety stock uses `ceil(1.65 * daily_sales_stddev * sqrt(lead_days))`; reorder point adds expected lead-time sales. These independence/stable-lead assumptions do not guarantee a service level.
- ABC uses 90-day net sales value ranked only within the authorized client/location, with 80%/95% cumulative thresholds. XYZ uses 28-day sales coefficient-of-variation thresholds 0.5/1.0; zero mean produces null.
- The demand what-if is explicitly a user assumption, cited to the authenticated request, with no assumed future receipts. Complete 120-day zero-sales history plus positive stock produces a dead-stock alert. Simulator unmet-demand records produce a censoring warning.

All data and backtest results are synthetic engineering evidence, not independent forecast accuracy or business outcomes. Read-only calculations return review recommendations only. API audit failure blocks the response. The endpoint records approved source IDs; denials do not expose queried resource evidence. The allow-listed `Registry` validates arguments and audits calls, including denials and invalid requests. The future supervisor must invoke this registry, not raw reader methods. Direct internal calculations enforce authorization but do not independently append audit events. Unknown tool names are recorded as `unlisted`, without logging attacker-supplied text.

Verification covers real SQL against an isolated seeded candidate: stock and forecast arithmetic, chronological holdout calculation, citation resolution, database write rejection, unchanged file hash, client/location/role/foreign-SKU denials, missing history, zero-sales missingness, what-if behavior, changed/missing candidate refusal, strict request fields, HTTP authentication, no-store responses and audit-failure handling. No new server or browser was started for this backend-only checkpoint.
