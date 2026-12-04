# RetailOps implementation paper

This is a new project-focused research draft. It does not overwrite the earlier retrieval manuscript.

## Use the LaTeX

Upload `main.tex` to Overleaf, select **XeLaTeX**, and compile. The architecture diagram and bibliography are included in that single file; there are no external image or bibliography dependencies. Locally, use XeLaTeX twice or Tectonic. The provided PDF was compiled from this source.

## What the paper includes

1. Problem, research questions and concrete implementation contributions.
2. System architecture and representative authenticated request paths.
3. Retail analytics, bounded domain agents and verified document retrieval.
4. Source labels, missing-data handling, access boundaries and provenance.
5. Project/task planning, HR capacity boundaries, client records and scenarios.
6. Supplied-file shopper segmentation and simulated replenishment, with their current limits.
7. Current forecasting method: separate selection, calibration and later evaluation.
8. Synthetic dataset description and the separate frozen research protocol.
9. Actual archived numerical results, baseline comparisons and interval undercoverage.
10. Limitations, future work, artifact availability and references.

The main research story is evidence-aware retail decision support. Forecasting supplies the quantitative experiment. The other modules are system capabilities, not independently demonstrated business improvements.

## You must add before submission

- Actual author names, affiliations and corresponding-author email in the author block.
- The required conference template and any page-limit adjustments. This is a single-column, 10-point A4 draft; current ICCIDC submission requirements and availability were not verified.
- An approved repository/artifact URL, if publishing the implementation. The working tree contains changes beyond the archived benchmark commit.
- Any required funding, conflict-of-interest, ethics and AI-use disclosures, based on your institution and venue requirements.
- Clarify overlap with your earlier paper and cite/disclose it if appropriate. Do not present the same experiments as newly performed research in two submissions.

## Add only when you have evidence

- An anonymized screenshot of the retail forecast and one planning workflow, if useful and allowed by the page limit.
- A later, unopened real-data evaluation for accuracy/generalization claims.
- A user study for usability or decision-quality claims.
- Real stock and lead-time evaluation for inventory savings or stockout-reduction claims.
- Consented customer histories and later outcomes for retention/churn claims.
- A separately specified retrieval experiment for answer quality; do not borrow a result from a different retriever or corpus.

## Checks performed

- Current Python regression suite: **367 passed**, 69 dependency warnings, 105.93 seconds. Raw log and JUnit results are in `evidence/`.
- `verify_results.py` recomputes MAE, RMSE, bias and WAPE from already saved predictions and checks the chain leaderboard. Run from the repository with `.venv/Scripts/python.exe paper_retailops_implementation_2026/verify_results.py`.
- The benchmark was not refitted or retuned. Archived results are not claimed as current operational-model accuracy.
- Source hashes and verification counts appear in `evidence/verified-results.json`.

No application code, private databases or original datasets were changed for this paper. The package omits row-level source data and runtime credentials. Author details remain explicit placeholders.
