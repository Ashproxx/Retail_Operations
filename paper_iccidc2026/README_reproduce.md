# Reproduce the research artifact

The manuscript evaluates the supplied application without modifying it. Private author package; do not upload the whole archive as a double-blind supplement without removing identifying source metadata.

## Contents

- `main.tex`, `references.bib`, `main.pdf`: manuscript source, verified bibliography and locally compiled PDF.
- `figures/`: TikZ architecture plus CSV-derived PDF/SVG/PNG charts.
- `results/`: raw access/retrieval/integrity/boundary CSVs; fixture; environment and source hashes; pytest evidence; derived tables and metrics.
- `scripts/evaluate.py`: controlled disposable-store experiments using original application components.
- `scripts/analyze_plot.py`: raw-data assertions, summaries, plots and LaTeX numbers.
- `implementation_evidence.md`, `research_position.md`, `review/`: implementation audit, positioning and source verification.
- `claims_evidence_matrix.md`, `limitations.md`, `submission_readiness.md`: review and remaining author decisions.
- The ZIP includes `source_snapshot/` with application, tests, dependencies and model-download helper for reproduction. It excludes runtime state, credentials, source workbooks, model weights and third-party paper full texts.

## Existing checkout

Run from the repository root, at revision `1089a939b19a079033e5d13d28bea84a1539dbec`. Use Python 3.12 in an isolated environment. The exact measured versions are in `results/environment.json` and the full environment listing in `results/environment_freeze.txt`.

```text
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-dev.txt
python -m pip install matplotlib pymupdf beautifulsoup4
python -m scripts.download_evaluation_model --output paper_iccidc2026/build/evaluation-minilm
python -m pytest -q --junitxml=paper_iccidc2026/results/pytest.xml
python paper_iccidc2026/scripts/evaluate.py --model-path paper_iccidc2026/build/evaluation-minilm --repeats 20
python paper_iccidc2026/scripts/analyze_plot.py
```

The model helper downloads the exact repository revision in `evaluation/models.json` (Apache-2.0 according to that manifest). It does not download a generative LLM. No inference service, operational database or credential file is required. New random HMAC keys exist only in memory. Experiments construct temporary databases; Windows may retain disposable Chroma file handles until the process exits.

For exact environment recreation, use the recorded versions rather than resolving loose version ranges indefinitely. Dependency installation can require downloading substantial CPU model/runtime packages. `verify_sources.py` optionally refreshes the primary-reference checks using network access; it is not needed to recalculate results.

## ZIP-only reproduction

Extract the archive. Run evaluation from its `paper_iccidc2026` directory. `evaluate.py` automatically chooses the bundled `source_snapshot` when a sibling application checkout is absent. Install `source_snapshot/requirements-dev.txt`, then run the model-download helper from inside `source_snapshot` so it can read its `evaluation/models.json`. Pass the resulting absolute model directory to `scripts/evaluate.py`. Run the copied tests from `source_snapshot`; write their JUnit file to `../results/pytest.xml` before calling `scripts/analyze_plot.py`.

## Experiment protocol

1. Verify model revision and source hashes. Use one PyTorch intra-operation thread (the script sets it).
2. Access: 8 roles x 8 domains x 2 stores; one synthetic policy per store/domain; three control configurations. Count denied requests, provider calls and returned hits. Expected permissions are independently specified.
3. Retrieval: six labelled documents plus one other-store distractor, 12 positives and 2 negatives. Direct rank evaluation uses k=3; pipeline uses k=4, cosine-derived threshold .35, lexical coverage .5, 160/24 word chunk/overlap settings and one or three passes.
4. Warm each of four configurations on all 14 queries once, then shuffle 20 repetitions with seed 20261011. Measure direct retrieval separately from pipeline wall time. Shared model and index avoid a changed-model comparison; the ablations retain synchronization.
5. Integrity: for each of six texts use separate scope per case; compare authorization+hash with full signed verification for seven protected-field/manifest disturbances, clean input and embedding-only disturbance.
6. Boundaries: delete a newer signed revision and query the old one; compare audit verification with/without a trusted three-event anchor under five disturbances and a clean control.
7. Summarize quality only over unique queries, checking repeat stability. Compute warm medians/P95 from all timed calls; P95 uses NumPy's linear interpolation. Wilson intervals are descriptive small-n illustrations, not population claims.

## Build the manuscript

Use **XeLaTeX** and BibTeX, or Tectonic (tested locally with version 0.17.0):

```text
xelatex main.tex
bibtex main
xelatex main.tex
xelatex main.tex
```

Alternatively: `tectonic --keep-logs --keep-intermediates main.tex`.

For Prism, upload `main.tex`, `references.bib`, `figures/`, and the generated `results/*.tex` with paths intact. The manuscript is a standard editable LaTeX project, not an IEEE two-column template. Select a XeLaTeX-capable build. The local PDF uses installed Times New Roman. If that font is absent, the source falls back to TeX Gyre Termes and emits a warning; that fallback must not be represented as exact Times New Roman compliance. Supply legally available Times New Roman fonts or confirm the alternative with organizers. No proprietary font files are redistributed.

Preserve the delivered results before rerunning: performance values vary by machine. Re-running the evaluation replaces the result CSVs. Re-run analysis and LaTeX together so figures, tables, abstract and conclusions remain consistent. The final validation script checks expected counts and PDF/source consistency.
