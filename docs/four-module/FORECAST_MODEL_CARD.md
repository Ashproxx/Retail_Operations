# Operational baseline forecast — version 2

Implementation: `app/ml/operational_forecast.py`, called by the existing scoped retail forecast workflow. This changes the local retail screen, not frozen research evaluations or test-label tuning. No trained executable artifact or external service is needed.

## Intended use and input

Forecast recorded transaction units for the authorized date/store/product selection. Missing dates remain unknown: at least 14 contiguous observed daily counts ending on the selected cutoff are required. Counts must be finite, nonnegative integers. The existing SQL filters enforce store access and exclude sales after the cutoff. This is not latent demand, customer churn, a purchase order or an employee-performance measure.

The API retains 1–90 day horizons, including the PDF's 7/14/30 days. Forecast results include model/rules version, cutoff, generation timestamp, horizon and a SHA-256 fingerprint of the aggregate date/value series. Source classification and query context remain supplied by the retail workspace; generated demo history cannot substantiate real-world accuracy.

## Selection and evaluation

With at least `14 + 5 × horizon` contiguous days, use five consecutive horizon-sized blocks at the end of the history. All earlier observations train the first fold. Compare naive, weekly seasonal-naive, seven-day moving average and existing SBA intermittent-demand baselines over the first two blocks. Select by mean absolute error with a deterministic model-name tie-break. The selected family is fixed for subsequent blocks.

Refit only on observations preceding each block. Blocks three and four supply out-of-sample calibration residuals. Block five supplies later evaluation MAE, RMSE, bias, WAPE and interval coverage. WAPE is unavailable when actual units sum to zero; it is never silently zero. No final research benchmark labels are opened or tuned here.

Finally refit the selected family through the requested cutoff to forecast the future. Calibration uses the existing finite-sample residual quantile at nominal 90% coverage. Errors are pooled across forecast leads; temporal dependence, repeated refitting and drift mean this is not a distribution-free coverage guarantee. The interface reports measured coverage on the later block separately from nominal coverage. Very short horizons may lack enough calibration residuals, so bands remain unavailable.

With less than the horizon-validation minimum, reuse the existing chronological one-step selector and return point predictions. Label those scores explicitly as selection-only; report no later horizon accuracy or intervals. Do not compare those scores as if they were a 30-day evaluation.

## Limitations and outstanding work

Validation has only two selection blocks and one later evaluation block; results are local diagnostics, not independent external accuracy. Stockouts constrain recorded sales. Product absence is not proof of zero demand. Aggregated scopes can mask changing product mix. Promotions, festivals, weather, future stock and later reviews are not predictors in this baseline workflow. Replenishment policy integration is present. Version 2 additionally accepts a server-resolved approved family for the simulated replenishment scope; see MODEL_LIFECYCLE.md for role-controlled capture, evaluation, approval, activation and rollback. Generic aggregate chat forecasts still use chronological selection. Shared promotion across other model tasks remains unfinished. No forecast automatically changes stock, staffing, prices or purchases.

Tests cover temporal ordering, later-label invariance of selection/calibration, store/cutoff isolation, zero denominators, missing dates, short-history fallback and the 7/14/30 day horizons. UI evidence displays provenance, separate selection/evaluation scores and calibration dates without replacing missing values with zeros.


Version 2 preserves the default numerical selection method. With an approved release, `model_name` is restricted to the four supported families and fixes the family independently of later validation labels. The family is refitted only through the requested cutoff. Saved approval evaluation and subsequent rolling diagnostics remain distinct. Release identity and optional input-drift evidence are added by the replenishment adapter; missing or incompatible releases use an explicit baseline fallback.
