# Claims-to-evidence matrix

All experimental claims use the final run in `results/`. Repetitions are not counted as independent queries. Paths below are relative to the project checkout unless they start with `results/` or `scripts/` (paper artifact).

| Claim | Manuscript location | Source / executable evidence | Measurement / boundary |
|---|---|---|---|
| Eight deterministic retail adapters, bounded sequential composition | Sections 1, 3, 4 | `app/integration/registry.py:REGISTRY`; `app/integration/orchestrator.py:execute`; `app/orchestration/router/classifier.py` | No learned multi-agent superiority claim |
| Trusted token context and role/store authorization before retrieval | Sections 3, 5 | `app/security/policy.py`; `app/integration/rag.py`; `scripts/evaluate.py:access_experiment` | `results/access.csv`: 128 cases/configuration, 35 allowed, 93 forbidden |
| Both authorization variants block 93/93 forbidden cases with zero provider calls | Abstract; Section 5 | `results/access.csv`, `results/summary.json` | Constructed role/domain/store matrix; returned-hit exposure, not generated leakage |
| HMAC binds complete chunk payload and separately stored manifest | Section 3 | `SignedRag.signature`, `VerifiedStore.retrieve`; `app/rag/contracts.py:Chunk` | Standard message authentication under uncompromised key |
| Full path detects 42/42 protected-field/manifest disturbances; hash path 6/42 | Abstract; Section 6 | `results/integrity.csv`; `scripts/evaluate.py:integrity_experiment` | Seven mutation types across six texts, excluding embedding-only tests |
| Zero clean-control false rejections | Section 6 | `integrity.csv`, variant `clean` | Six cases per configuration; no general false-positive rate claim |
| Embedding modifications not authenticated | Sections 3, 6 | MAC does not include embedding vector; `integrity.csv`, `embedding_only` | Six accepted returned hits per configuration; no rank-effect estimate |
| Old signed revision survives newer revision deletion | Sections 3, 6 | `results/boundaries.csv`, first row | One concrete replay counterexample; no latest-version head |
| Unanchored audit accepts truncation, deletion and recomputed chain | Section 6 | `app/security/audit.py:verify_chain`; `app/integration/runtime.py`; `results/boundaries.csv` | Five disturbances plus clean control, each anchored/unanchored |
| 12/12 top-one and Recall@3; MRR@3 = 1 | Abstract; Section 5 | `results/retrieval.csv`, repeat 0; `analyze_plot.py` | Twelve authored positives, stable across repeated runs |
| Relevant evidence returned for 8/12 positives; 2/2 negative abstentions | Abstract; Section 5 | Same CSV, `status`, `evidence`, `relevant_evidence_returned` | No generated-answer or entailment score |
| One-pass and three-pass outcomes identical | Sections 5, 7 | `full` versus `full_one_pass` records and traces | Fixture-specific negative ablation result |
| Latency figures and table | Abstract; Section 5; Fig. 2 | `retrieval.csv`, `summary.json`, generated `metrics.tex`, `retrieval_table.tex` | 280 warm serial pipeline calls/configuration; median and linear-interpolated P95 |
| Existing regression suite passed | Section 7 | `results/pytest.xml`, `pytest.log` | 210 passed, zero failures/errors/skips; no live LLM or production deployment proof |
| No confidentiality from hashes / no freshness from MACs | Sections 3, 6, 7 | Verified RFC 2104; code field inspection and counterexamples | Explicit separation of security properties |
| Authorization-first retrieval is prior work | Sections 1, 2 | Arceo/Narsing 2026; Bhatt et al. 2025 primary records | Applied case-study novelty only |

## Final reviewer audit

- **Novelty:** modest but specific; evaluation artifact and negative boundary results. No claim of first secure RAG or algorithmic advance.
- **Problem/objectives:** each RQ maps to a suite and manuscript finding.
- **Method:** input constructions, key assumption, corpus size, model revision, settings, timing exclusions and metric definitions are explicit.
- **Comparisons:** only executable same-system ablations are numeric baselines. Literature systems are compared conceptually.
- **Discussion:** explains the lexical gate failure, MAC value and missing freshness/index coverage.
- **Reproducibility:** raw CSV and source hashes preserved; figures and LaTeX numbers generated from those records.
- **Remaining weaknesses:** small authored fixture, no independent held-out evaluation, no live generation, modest novelty. See `limitations.md` and `submission_readiness.md`.
