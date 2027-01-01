# Evidence map

Paths are relative to the Retail_Operations repository.

| Manuscript content | Evidence |
|---|---|
| Bounded graph and advisory conflict handling | app/integration/orchestrator.py |
| Signed retrieval and authorization before query | app/integration/rag.py |
| Current operational forecast and five-block split | app/ml/operational_forecast.py; docs/four-module/FORECAST_MODEL_CARD.md |
| Workbook counts and missingness | docs/ml/DATA_AUDIT.json; docs/ml/DATA_CARD.md |
| Frozen results and chain selections | docs/ml/FORECAST_RESULTS.json |
| Saved test actual/predicted pairs | validation-output/ml/forecast-benchmark-final/test.json |
| Archived temporal protocol | scripts/benchmark_forecasting.py; validation-output/ml/forecast-benchmark-final/selection.json |
| Planning permissions and persistence | app/business/routes.py; app/business/service.py; app/business/store.py |
| Source-labelled simulated replenishment | app/live_demo/replenishment.py |
| Shopper scope and limits | docs/four-module/SHOPPER_SEGMENTS.md; app/ml/customer_segments.py |
| Remaining development gaps | docs/four-module/STATUS.md |
| Fresh regression evidence | current-tests.log; current-tests.xml in this directory |
| Recomputed archived error metrics | verified-results.json; ../verify_results.py |

No new model fitting, independent customer evaluation, browser acceptance or field study was conducted for this manuscript. The benchmark's historical commit is not the complete current working tree. The verification script requires the existing repository artifacts, which are not copied into the portable paper ZIP.
