# Local retail-shopper RFM snapshots

**28 November update:** The CLI and file preview described here now have an additive authenticated persistence/review path. See [SHOPPER_HISTORY.md](SHOPPER_HISTORY.md) for saved local imports, immutable snapshots, reviewer decisions and observed follow-up. The CLI itself still does not persist or share files; candidate classifier serving remains separate. Earlier missing-feature notes below describe the original checkpoints, not the current persistence capability.

This is a local command-line foundation, not a completed shopper dashboard or churn model. It does not change operational databases, infer shopper identities, connect to business-client records or send retention messages. Inputs and outputs can contain private customer identifiers; keep them local and outside Git. CLI files have no role-based sharing layer; use trusted local file access only. The separately authenticated website preview described below does not persist or share uploaded files.

## Input and run

Supply one JSON object following `shopper-input.example.json`. The included example is entirely simulated. Use existing verified stable shopper IDs for real data; never assign identities to anonymous sales. Each file declares one store, currency and provenance. Split mixed stores, currencies and sources before import; no exchange rate is inferred. Currency is an uppercase three-letter code; the caller must verify its meaning and minor-unit scale. `amount_minor` is a positive integer (not a floating price or boolean).

Customers need a unique ID and `known_on` date. Events require unique event IDs, customer ID, order ID, sale/refund kind, occurred date, known date and positive amount. Supply exactly one aggregated sale per order, not line items. Refunds reference that order and customer and cannot exceed its sale. Include pre-window purchases needed to validate later refunds. Dates use the store's business calendar; the cutoff includes the entire stated day. Late ingestion must retain its actual known date. The tool validates internal consistency, not real-world identity or history completeness.

From the repository in PowerShell, with the existing `.retailops` directory:

```powershell
.venv/Scripts/python.exe -m app.ml.customer_segments --input docs/four-module/shopper-input.example.json --output .retailops/shopper-demo-20261101.json
```

Choose a new output filename each time; existing files are never overwritten. Input and output are limited to 10 MB. Output includes assignments, group sizes, rules/version/hash, observed-input hash, scope, cutoff and a checksum. Checksums detect accidental corruption, not malicious tampering. A crash during writing may leave an incomplete file; validate JSON and checksum before use and write a new filename on retry.

## Definitions

- Recency: days since the latest positive sale in the inclusive history window. Missing purchases produce null recency, not zero.
- Frequency: distinct positive sale orders in the window. Later fully refunded purchases still count as purchase occasions.
- Monetary: those orders' gross amount minus linked refunds occurring and known by cutoff. Refunds do not reset recency; refunds against pre-window purchases are excluded from window monetary value.
- Activity: recent when recency is at most `recent_days`; otherwise inactive. No in-window purchase is a separate state, not proven churn or a proven new customer.
- Frequency groups: none, single purchase, occasional, repeat at `repeat_orders` or more.
- Value groups: none without purchases; otherwise high at `high_value_minor` or more, standard below. Thresholds are declared rules, not learned or validated customer value.

No scaling, trimming, winsorization or clustering is performed. Outliers remain in integer monetary values. Review extreme values at the source. Rules are versioned as `shopper-rfm-1`; all actual parameters and provenance are saved with each assignment snapshot. These describe purchase behavior, not sensitive traits or independent accuracy.

## Changes over time

For a later cutoff, supply the complete history and roster again and pass a prior generated report:

```powershell
.venv/Scripts/python.exe -m app.ml.customer_segments --input .retailops/shopper-later-input.json --previous .retailops/shopper-demo-20261101.json --output .retailops/shopper-later-snapshot.json
```

Comparison requires the same store, currency, source, history start and rules and a strictly later cutoff. The prior checksum is verified. The new report records group transitions and IDs entering or missing from the roster; disappearance is not a churn label. Changes may reflect late data or corrections as well as behavior. Old reports are retained. Different rules or window starts require a separate, non-comparable snapshot.

Still missing: authenticated shopper import/persistence/UI, scheduled snapshot management, data-quality review, dashboard integration and production model lifecycle. Genuine customer histories and later outcomes are required before accuracy claims. This implementation alone does not satisfy the entire PDF customer-analytics requirement.


## Inactivity cohorts and local classifier evaluation

`app.ml.customer_cohorts` builds repeat-shopper cohorts from the same validated history. Each cohort declares `history` (the complete SegmentInput object), `inactivity_days`, `horizon_days`, `observed_through` and `followup_complete` (default false). Features use only purchases and refunds known at the feature cutoff. Eligible customers need two in-window purchases and must not already meet the inactivity threshold. The label asks whether there was no positive purchase in `(cutoff + horizon - inactivity_days, cutoff + horizon]`. A purchase exactly at the left boundary does not count. Refunds do not reactivate customers.

Incomplete follow-up or observation before the label date yields null labels, not assumed churn. Later-ingested purchases known by observed_through may resolve labels but never alter cutoff features. Completeness is explicitly declared, not verified against an independent source. The labels measure inactivity, not intent to leave.

For evaluation, supply a JSON object with `training`, `validation` and `test`, each containing a cohort declaration as above. All three must use the same store, currency, source, inactivity definition, horizon and feature-window duration. Earlier labels must be known strictly before the next feature cutoff. Training/validation require both label classes; inadequate data produces an insufficient-data report.

```powershell
.venv/Scripts/python.exe -m app.ml.customer_evaluation --input .retailops/shopper-cohorts.json --output .retailops/shopper-evaluation.json
```

The fixed model is StandardScaler fitted on training only plus logistic regression (C=1, lbfgs, seed 42, maximum 1000 iterations). Non-convergence prevents evaluation. Features are recency, order frequency and net monetary amount. Decision threshold is selected only on validation from 0.25, 0.5 and 0.75 by F1; ties prefer 0.5 then the lower threshold. Do not repeatedly open final labels and retune. To revise the procedure, reserve a genuinely later unopened test cohort.

Reports include split dates/hashes/exclusions, validation threshold tradeoffs, test precision/recall/confusion counts, average-precision PR-AUC, Brier score and reliability bins. Single-class test cohorts have unavailable PR-AUC/ROC-AUC. A transparent rule flags shoppers who would cross the inactivity threshold by the horizon without a new purchase; it returns an uncalibrated binary flag. Comparing probability metrics for that flag does not make it a calibrated probability. Standardized coefficients are associations, not causal explanations. The report uses the same exclusive, checksummed, data-only local output format; no pickle or executable model artifact is loaded.

These procedures are tested with explicitly synthetic fixtures. No customer dataset has been used to claim independent accuracy or retention gains. Returning shoppers can occur in successive temporal cohorts; uncertainty and independent-customer benchmarking are not implemented. Authenticated imports/dashboard, approved model promotion/rollback, inference serving, monitoring and retention-action review remain incomplete.


## Candidate batch preview

A saved successful local evaluation can produce an explicitly unapproved preview for a later supplied history:

```powershell
.venv/Scripts/python.exe -m app.ml.customer_predict --model .retailops/shopper-evaluation.json --input .retailops/shopper-new-input.json --output .retailops/shopper-preview.json
```

This loads only checksummed JSON coefficients and scaler values, never executable model files. It requires matching store/currency/source and feature-window duration, a cutoff strictly after the final evaluation observation date, supported feature order/version, finite numeric parameters, positive scales and a valid threshold. Invalid models fail closed without producing a preview; there is no silent model switch. Only active repeat shoppers are scored, using the same shared feature order and cutoff rules as evaluation. Other supplied shoppers are listed as excluded, not assigned an invented risk.

Output records prediction version, UTC generation timestamp, evaluated-model hash, input hash, cutoff, source, threshold and per-shopper probability/review flag. Feature contributions are standardized log-odds associations relative to training means. They are not causal risk drivers. Local files can contain private shopper identifiers and must remain private. Checksums detect corruption but do not authenticate the model author or confer approval. Re-running with an existing destination is rejected.

A batch diagnostic reports mean feature shifts relative to saved training means/scales, with eligible row counts. Empty eligible batches return unavailable shifts. This is descriptive input shift, not a significance test, validated drift alarm or measured deterioration in accuracy; later ground truth is needed for the last claim. Constant training features use StandardScaler's unit-scale fallback. No model promotion, outreach or price change occurs. Authenticated import/dashboard, role-controlled approval/activation/rollback, production serving and ongoing monitoring remain incomplete.


## Authenticated website preview

In Retail Operations, connect and open **Shopper segments · supplied-file preview**. Select the same JSON schema and choose Preview segments. Admin, management and store-manager grants are required; non-admin grants must include the declared store. The server streams at most 10 MB, validates identities/order/refund rules, applies store scope, returns no-store responses and audits the operation without raw customer data. Role checks occur before reading the body. This endpoint does not add a planning database dependency.

The preview labels the supplied source, store, currency and cutoff, shows behavioral group counts, and exposes rule limitations. Customer IDs are not placed in the summary table. Download private snapshot JSON only when needed; it contains assignments and IDs and uses the same checksummed format as the CLI. File changes, navigation and disconnect invalidate pending results. The upload is analyzed in memory and is not an operational import or persistent shared customer store. A failed request does not create a report in the database. Restart an existing owned development server to load the added Python route, after checking its process; never start a duplicate.

The standalone preview remains read-only. Persistent authorized ingestion, snapshots and reviewed follow-up are now documented in SHOPPER_HISTORY.md; approved model serving, saved batches and later-label observations are documented in SHOPPER_MODELS.md. Real-browser acceptance and independent label/benchmark validation remain incomplete. Management access is enforced by the server even if the form is visible to another connected role.


### Group characteristics and exact website numbers

Snapshots now include `segment_characteristics`: observed minimum/maximum recency days, purchase-order frequency and net monetary minor units for each behavior group. The authenticated table shows those ranges alongside group sizes. These are descriptive ranges of supplied shoppers, not confidence intervals or population estimates. No-purchase recency remains null/Not recorded; recorded zero orders and zero net value remain zero. Fully refunded orders still count in frequency, and monetary ranges use linked refunds known at cutoff. Outliers are not clipped. Existing snapshot comparison uses unchanged assignment rules; earlier saved snapshots remain usable, without retroactively adding characteristics.

The browser rejects numeric values outside exact safe integers before submission. The endpoint independently rejects amounts/rule thresholds above 9,007,199,254,740,991 and computed shopper net totals above that boundary. This prevents JavaScript rounding from silently changing money or downloaded snapshot checksums. Use the local Python CLI for larger integer values; that path retains exact integer amounts. The website does not silently round, cap, convert currency or drop large shoppers. If an older running server omits group characteristics, the table shows Not recorded until the inspected server is restarted.


### Human-review retention suggestions

Local candidate batch previews now attach `retention_review` to threshold-flagged active repeat shoppers, with version `shopper-human-review-1`. Each review carries the exact cutoff RFM feature values and a short checklist: verify identity/history completeness, review documented service issues if any, and consider a permission-checked optional service check-in. Contact permission/preferences and service-issue history are explicitly missing context, not inferred facts. No messages, discounts or operational changes are executed.

Suggestions are generic, unevaluated review prompts. They are not approved actions, causal explanations, guaranteed savings or measured retention uplift. Unflagged shoppers have a null review; this does not prove that they will be retained. Ineligible shoppers remain excluded rather than receiving a fabricated risk or action. Future purchase outcomes cannot alter cutoff suggestions. The authenticated RFM website remains separate from this local candidate report; persisted review decisions, authorized action workflows and approved-model serving remain incomplete.
