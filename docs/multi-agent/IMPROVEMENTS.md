# RetailOps AI and ML improvement checklist

The `improvements` branch builds on the restored Phase 7 workspace at `90f526c`. The interface is intentionally unchanged. This checklist covers the 56 review findings. Implementation refers to the backend behavior described below. Partial work includes supported cases with remaining evaluation, data or workflow gaps. None of the tests establish production accuracy.

**28 implemented · 23 partial · 5 UI deferred**

| ID | Priority | Finding | Status | Scope and remaining work |
|---|---|---|---|---|
| R01 | P0 | Prevent a successful answer to a different question | Partial | Explicit profit, comparison and individual-risk questions stop early. Scope and selected measurements are checked again before success. More unsupported measures need independent labels. |
| R02 | P0 | Keep ticket filters through aggregation | Implemented | Category, priority and status apply before counts. Missing category coverage withholds the answer and a known empty cohort gives zero. |
| R03 | P0 | Handle both halves of a question | Implemented | Opening and resolution use separate dates and matching evidence for the same requested window. No backlog change is inferred. |
| R04 | P0 | Return the actual due and overdue tickets | Implemented | Deadline lists sort and page the actual matching IDs. Total count is independent of page size. |
| R05 | P0 | Preserve project scope and period on follow-ups | Partial | Follow-ups preserve project and opening window. Ambiguous pairs and filtered continuations ask for clarification. Named subsets of larger portfolios still need explicit selection. |
| R06 | P0 | Respect changes and multiple stores | Implemented | The classic store resolver restricts sales and inventory to recognized stores. Ambiguous names require selection. |
| R07 | P0 | Make approved history stable across refreshes | Partial | The generator keeps dated observations stable across refreshes and compares overlaps before publishing. A versioned correction workflow is still needed for conflicting imports. |
| R08 | P0 | Do not turn incomplete work green | Implemented | Unexplained task loss, inconsistent points or unapproved scope changes withhold project health. |
| R09 | P0 | Validate leave and hours before summing | Implemented | Leave status is normalized. Invalid attendance and overbilled allocations are excluded from the affected calculations. |
| R10 | P0 | Stop reusing the wrong employee | Implemented | A new unresolved employee clears the prior subject. Shift questions require an authorized roster match. |
| R11 | P0 | Propagate a required human review | Implemented | A flagged line keeps the response escalated even when another tool succeeds. |
| R12 | P0 | Reconcile returns to source transactions | Implemented | A return consumes its sale balance transactionally. Separate administrator exceptions record condition and destination. Unsellable goods remain quarantined. |
| R13 | P0 | Make the short-history forecaster executable | Implemented | Short series use an executable forecast family. Missing calibration has an explicit reason. |
| R14 | P0 | Keep order and delivery metrics honest | Implemented | Aggregated daily sales cannot establish basket, shipment or intraday statistics. Missing delivery evidence stays unknown. |
| R15 | P1 | Treat the model’s route as a proposal | Implemented | Explicit rules constrain proposed model readers and draft types. A conflicting model reply falls back to deterministic routing. |
| R16 | P1 | Clarify the missing information in plain language | Partial | A store-only response can complete the 12.5% scenario. Lead-time choices are recognized. Some selector prompts still use technical identifiers. |
| R17 | P1 | Separate timeouts from failed reasoning | Partial | Timeout, busy, invalid and unavailable steps are recorded separately. Fresh repeated cold-start Qwen latency measurements remain open. |
| R18 | P1 | Check coverage per formula | Implemented | The item and portfolio calculations require recent contiguous windows appropriate to each formula. |
| R19 | P1 | Distinguish a reorder gap from a proposed purchase | Implemented | The reorder alert states how far stock is below the trigger. Inbound, lot constraints and an optimal order remain unverified. |
| R20 | P1 | Separate fulfilled sales from latent demand | Implemented | Fulfilled units and recorded unmet demand are separate. Zero stock alone cannot establish lost demand. |
| R21 | P1 | Validate the promotion model outside its own calendar | Partial | The offline challenger estimates prior campaign effects and reports bias, wins, ties, losses and ordinary periods. Independent real campaigns and unseen demand regimes remain open. |
| R22 | P1 | Keep the requested horizon and render the chart | Partial | Store and date follow-ups retain the horizon. Chart data uses the requested series. An immutable result ID and UI changes remain out of scope. |
| R23 | P1 | Explain unavailable prediction intervals | Implemented | Short horizons expose calibration eligibility, interval width and holdout diagnostics where available. |
| R24 | P1 | Answer the staffing gap with both sources | Implemented | A gap requires consistent hours and dates from employee and project evidence. Different periods withhold a gap and delay causality remains unknown. |
| R25 | P1 | Make team skill recommendations specific | Partial | Team coverage is distinct from combined-role requirements. Availability, proficiency levels and differentiated project role data need richer inputs. |
| R26 | P1 | Decline individual attrition predictions directly | Implemented | Individual resignation or burnout rankings are declined. The system offers recorded team measures. |
| R27 | P1 | Answer “which” questions with a ranked list | Implemented | Overdue project rankings include tied leaders and withhold the ranking when a project lacks reconciled evidence. |
| R28 | P1 | Keep project indicators consistent with their inputs | Partial | Task and sprint totals are reconciled. Additional independent cost inputs and confirmed delay reasons remain open. |
| R29 | P2 | Only expose supported engineering measures | Implemented | Density requires an approved, comparable nonzero delivery size and verified defects. Cost estimation remains unavailable without calibrated inputs. |
| R30 | P1 | Recover meaning across FAQ paraphrases | Partial | Retention questions include paraphrases and spelling variants. Broader held-out retrieval and multilingual evaluation remain open. |
| R31 | P0 | Detect unparsed policy conflicts | Implemented | Unparsed current retention rules block an automatic answer. The response cites conflicting documents and requests policy-owner review. |
| R32 | P1 | Answer ticket deadlines using event history | Implemented | Resolved ticket summaries compare dated events with the recorded deadline. A resolved reply uses the verified resolution date. |
| R33 | P1 | Track action items separately from meeting quotations | Partial | Latest meeting and open-action filters handle completion, unknown status and conflicting revisions. Cross-meeting tracking needs stable action IDs. |
| R34 | P1 | Offer drafts the current role can actually create | Partial | Weekly drafts specify the prior calendar week. The backend supports authorized ticket drafts and separate reviewers. Role-specific interface controls are deferred. |
| R35 | P1 | Resolve uncertain deliveries without duplicate sends | Partial | Provider reconciliation records an evidence reference without retransmitting. A dedicated operator queue and warnings for unsaved browser edits are deferred. |
| R36 | P1 | Handle ordinary language in real mode | Implemented | Ordinary real-store wording is normalized. Unsupported financial and quarterly measures are withheld. |
| R37 | P1 | Add reliable reporting periods and source freshness | Partial | Store-local dates use event time for today and yesterday. Stock and sales freshness are separate. Arbitrary historical periods are unavailable. |
| R38 | P1 | Make unknown quantities resolvable | Implemented | Authorized physical counts reconcile later movements before separate approval. Confirmed zero and duplicate approvals are covered. |
| R39 | P1 | Keep duplicate protection when a user retries | Partial | Transaction IDs and payload checks survive server restart. The scoped history endpoint supports review. Persistent browser retry IDs are deferred. |
| R40 | P2 | Keep weather relevant to the chosen store | Implemented | Explicit store mappings support localized Open-Meteo forecasts. Unmapped locations cannot establish local weather. Tested with mocks. |
| R41 | P1 | Preserve single dates and typed parameters | Implemented | Explicit dates constrain both ends of a single-day query. Typed and textual forecast horizons share a value. |
| R42 | P1 | Preserve discounts and show assumptions | Partial | A percentage discount produces an advisory price with the original amount intact. The pinned schema still rejects missing unit cost. |
| R43 | P1 | Screen vendors for feasibility before ranking | Partial | Known demand and stock are required to rank feasible vendors. Partial capacity is identified. Lot size and landed cost require additional source data. |
| R44 | P1 | Preserve order identity and distinguish status from a promise | Implemented | A changed order ID clears the prior selection. Recorded status, deadlines and delivery dates are distinguished. |
| R45 | P1 | Separate customer-service evidence and client support | Partial | Store policy answers retain corpus and store scope. A common document owner and revision schema across workspaces remain open. |
| R46 | P2 | Report model limits in the model dashboard | Implemented | The model dashboard backend respects the selected store and identifies unsupported comparison horizons. |
| R47 | P2 | Strengthen shopper-model release criteria | Partial | Candidate releases require a two-class later holdout and improvement over the training base rate. Calibration and later drift are reported. Real intervention costs and independently observed outcomes are unavailable. |
| R48 | P1 | Put the answer above the diagnostics | UI deferred | The user requested the current interface be preserved. Changing the placement of diagnostics requires a later UI decision. |
| R49 | P1 | Reduce evidence repetition | UI deferred | Grouped evidence drawers and layout changes are deferred to preserve the interface. |
| R50 | P1 | Give executives an actionable summary | UI deferred | The backend ranks overdue projects. Executive cards and drill-down interactions remain unchanged. |
| R51 | P1 | Keep context visible when users change scope | UI deferred | Visible client and store switching, recovery indicators and navigation behavior remain unchanged. |
| R52 | P2 | Make evidence, charts and exports usable with a keyboard | UI deferred | Keyboard controls, chart interactions and assistive technology testing remain outstanding. |
| R53 | P1 | Use a stable measure of answer quality | Partial | Frozen developer expectations score scope, status, date, measurements, exact evidence and extra calls separately. Independent human labeling and agreement measurement remain outstanding. |
| R54 | P1 | Control the cost of polling and repeated audit checks | Partial | Transactional totals and event-date indexes reduce repeated ledger work on new imports. Existing databases use a scoped fallback. Sustained concurrent audit and polling benchmarks remain open. |
| R55 | P2 | Split long paths into independently testable steps | Partial | Store resolution, requirements, ticket cohorts, physical counts and evaluation are separate modules. Further decomposition of the supervisor and legacy orchestrator is open. |
| R56 | P2 | Make supported capabilities obvious at startup | Partial | Real answers distinguish unavailable sources and synthetic drafts keep date labels. A startup capabilities screen is deferred. |

## Delivery review

Sending is disabled by default. For an unresolved SMTP handoff, check the provider record against the reserved Message-ID, recipient and revision. A scoped administrator or management reviewer other than the author can use `POST /api/specialists/clients/drafts/{identity}/reconcile`. Supply a new UUID in `operation_id`, the current `expected_version`, the `outcome` of `server_accepted` or `confirmed_failed`, and an `evidence_reference` such as a provider trace ID. Keep private message text and credentials out of this reference. A reservation still marked sending requires a 15-minute wait. When evidence remains inconclusive, leave the reservation unresolved. Both confirmed outcomes preserve history and block replay. Server acceptance does not prove inbox delivery.

## Real stock review

- `GET /api/stock/missing` lists unknown balances within the authorized scope. Use `GET /api/stock/entries` with `client_id`, `location_id` and `sku_id` for recorded movements.
- `POST /api/stock/counts` takes the same identifiers, an offset-aware `counted_at`, integer `quantity` and `reason`. A count includes events at that exact instant. Only later movements adjust it.
- A different authorized manager or administrator checks `GET /api/stock/counts/{id}` and approves with `POST /api/stock/counts/{id}/approve`. Changed activity invalidates the preview. The original records remain available.
- New store imports may include an IANA timezone. Existing imports use Asia/Kolkata. `--store-weather` takes a local JSON file mapping authorized store identifiers to latitude and longitude pairs. Test weather with mocks.

## Verification

A temporary legacy workspace migrated across seven days with 1,365 overlapping observations unchanged. Deliberate staged changes and deletions blocked publication, leaving the active snapshot usable. The first migration anchors finalized records at the latest verified legacy publication. Earlier overwritten values cannot be reconstructed.

Two local `qwen2.5:7b` recovery trials exercised refused connections and a silent listener. Both returned the same stock value through rules and the restored model. The restored calls took 14.8 and 1.2 seconds respectively. These are two observations, with no claim of sustained latency or independent routing accuracy. Repeat with `python -m tests.platform.evaluate_phase6_outage` when the local model is loaded or available to Ollama.

Run the following commands from the repository root with the development and auxiliary dependencies installed.

```sh
python -m pytest -q
python -m tests.platform.evaluate_phase6_answers
python -m app.specialists.evaluate_forecast --challenger
python scripts/check_branch_scope.py --ci
ruff check
ruff format --check
git diff --exit-code 90f526c -- web app/enterprise/static app/auth/static
```

The SQL evaluation is developer-authored. It compares 15 synthetic HTTP answers, 66 fields and 21 groups of references. The stricter per-measure test in `tests/platform/answer_quality.py` uses frozen expectations. Extra readers never improve the score. A wrong store, missing supporting ID or unrelated citation fails the case even when the value is correct.

The offline comparison across three synthetic seeds evaluated 12,672 windows. The challenger improved 2,572, tied 8,884 and worsened 1,216. Each seed reduced aggregate WAPE by about half a percentage point, with remaining underprediction. This diagnostic shares the simulator calendar and cannot justify switching the operational model. A separate regression shifts the campaign dates. Actual email, live business feeds, independent human grades and physical-device accessibility checks were outside this run.
