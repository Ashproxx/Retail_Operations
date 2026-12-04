# Submission-readiness report

Prepared 11 October 2026 for the authors' review. The manuscript is an implementation-based research draft with executed experiments. It has not been submitted, and acceptance or screening compliance is not asserted.

## 1. Defensible contribution

An applied, reproducible ablation study separating role/store access control, signed chunk authenticity, index integrity, revision freshness and audit continuity in a functioning retail application. The negative findings and source-traced boundaries are the contribution. RBAC, HMAC and authorization-first retrieval are established techniques; algorithmic novelty is not demonstrated.

## 2. Successfully executed experiments

- Complete existing regression suite: 210 tests passed, with no failures, errors or skips.
- Access matrix: 128 role/domain/store cases for each of three configurations (384 recorded observations).
- Retrieval and latency: 14 authored queries across four configurations, each repeated 20 times (1,120 pipeline observations plus separately measured direct retrieval timings).
- Integrity: nine input conditions across six texts and two configurations (108 observations).
- Boundary probes: one old-revision replay and 12 clean/adversarial anchored/unanchored audit checks.
- Recalculation, chart generation, bibliography verification and artifact validation are preserved in the package. See `results/artifact_validation.json` for the final PDF and source checks.

## 3. Strongest measured findings

Both authorization-enabled variants stopped all 93 forbidden requests before calling the vector provider, while returning evidence for all 35 allowed requests. The full signed variant detected 42/42 protected-field/manifest disturbances versus 6/42 with authorization plus an unkeyed hash. Neither variant detected six embedding-only modifications. All 12 labelled positive queries ranked their expected document first, but only eight passed the pipeline's evidence gate; an extra two retrieval passes did not improve outcomes. Older signed evidence and unanchored audit rollback counterexamples prevent broader integrity claims. Exact warm timing statistics are in `results/summary.json` and generated into the manuscript.

## 4. Remaining limits

Small development fixture, modest case-study novelty, no independent held-out corpus, no live generative-model evaluation, no production workload or scaling experiment. Optional LLM output and trusted-ingestion poisoning remain unevaluated. A prior literature-review manuscript was not supplied. The evidence establishes bounded behavior, not general security or production accuracy.

## 5. Required author checks

Authors should personally verify the methods and findings, confirm their contributions and permissions to publish the source/fixtures, choose the appropriate CMT session, and review all citations. No author names or affiliations were invented. Keep the review manuscript anonymous. The private ZIP contains repository fingerprints, paths and source metadata; prepare an anonymous supplement separately if one is submitted.

The conference website explicitly mentions AI-content screening. This paper was prepared with AI assistance; no detector-evasion rewriting or screening-score claim has been made. Authors need to confirm what assistance is permitted and what disclosure or revision is required. No Turnitin, plagiarism or AI-detection screening was executed.

## 6. Formatting and submission constraints

The [official author instructions](https://iccidc.com/call-for-papers/) specify single-column, single-spaced, 10-point Times New Roman for initial submission, with double-blind review described on the same page. The manuscript follows that initial format rather than IEEEtran. The page contains inconsistent length language (8–14 pages in one sentence and a maximum of 12 in another), and different similarity thresholds in its review and submission sections. The authors should confirm the current instructions with the organizers rather than treating an inferred limit as definitive. The listed paper deadline was **15 October 2026** when checked on 11 October 2026.

[Special Session 13](https://iccidc.com/special-sessions/) explicitly includes data provenance, traceability, reproducibility and data-pipeline evaluation, which support this paper's positioning. Acceptance would require migration to the notified proceedings template.

The final PDF has eight pages. Local LaTeX compilation succeeded with embedded Times New Roman, 12 resolved citations, no undefined references, and no overflowing text boxes. All eight rendered pages were visually inspected. The source is editable and arranged for upload to Prism, but no Prism session was available to test its hosted build. A remote environment without Times New Roman will fall back to TeX Gyre Termes and require font-compliance review. The ZIP does not distribute proprietary fonts.

**Assessment:** complete research artifact for substantive author review; not certified as ready for immediate conference submission. The smallest research improvement is a fresh, independently labelled query set. The immediate submission blockers are author review, permissions/anonymity handling and confirmation of the conference's AI-assistance and conflicting screening instructions.
