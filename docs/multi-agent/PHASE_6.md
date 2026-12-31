# Phase 6 · Supervisor and evidence checks

The implementation follows sections 6.1–6.4 of the RetailOps AI Project Status Report. It runs in the existing four-specialist chat at `POST /api/supervisor/chat`. The working branch is `phase-6`, created from `codex/black-silver-ui` at `16233dd`. Its base was fast-forwarded from `0495114` to the 29 additional commits through `origin/phase-5` at `6b076a5134052c871cafe7c7c7d7802efbad0109`.

## What a user can verify

1. In Assistant, select a client with no project or SKU and start a new conversation. Ask “What is the lead time?” The supervisor asks whether you mean supplier delivery or project task completion. No reader should run.
2. For the synthetic first client, reply “Project completion for project-1”. The answer shows elapsed time for completed tasks, with an explanation of what that means for the completion date. Open **View evidence** with Enter. The execution panel lists the readers, elapsed times and how many claims were checked against the snapshot.
3. Ask about inventory for one SKU and location, then ask about supplier lead time. The answer distinguishes the supplier's recent observed mean from its quoted time. Missing observations remain unknown. Changing scope in the website starts a new conversation.
4. Ask for a weekly report and then ask which tickets are overdue. The draft has no delivery action. A lack of ticket observations leaves coverage unknown. Approval remains a separate workflow.
5. Ask “How many staff are available?” The requested measurements show the minimum and maximum daily counts on working days over the next seven calendar days. The calculation uses approved leave and recorded holidays. It does not add daily counts together. Billable share uses total billable hours divided by total allocated hours in complete approved weeks from the previous four weeks. Missing hours or a zero denominator leave the share unknown.
6. Select a SKU and location, then ask “Compare sales over the last seven days.” Look for fulfilled units and revenue, their absolute differences from the preceding period and the percentage changes. A zero prior total leaves the percentage undefined. A request about financial stock markets receives clarification.

The supervisor stores fixed topics and selected IDs. Scope includes principal, role, session, location grants, client grants and snapshot identity. Previous selections expire after 24 hours of inactivity. Mixed inventory and project context requires clarification. Authorization is repeated on reads and cache hits. For a selected client, a missing record ID prompts a check of reader access before requesting more IDs. Weekly drafts also require access to project evidence. Explicit ticket collections, recognized weekly updates and clearly named multi-reader requests use rules to prevent the classifier from replacing their scope.

## Reporting scope

For the 1 December 2026 fixture, select client-1 and project-1 and ask how many tickets were opened. Counts include tickets resolved after opening. They use all scoped records before display limits. Each answer shows its date range.

| Requested period | Inclusive dates in 2026 | Openings from SQL |
| --- | --- | ---: |
| Yesterday | 30 November | 2 |
| This calendar week | 30 November | 2 |
| Previous calendar week | 23–29 November | 17 |
| Past 7 days | 24–30 November | 16 |
| Past 30 days | 1–30 November | 63 |

Only completed days before the snapshot count. A week starts on Monday. On Monday the new week has no completed days. Unobserved scope stays unknown, while a recorded history with no openings inside the period gives zero. Ask “What about the last 30 days?” to switch windows. Unsupported and conflicting periods prompt clarification.

For client-1 with no SKU selected, ask “Can this store cover a rise in demand of 12.5% for all SKUs?” A new conversation without a location asks for one. A selection of location-2 gives 15 of 32 SKUs at risk. Clear the filter and ask about all stores for 39 of 64 across two stores under the administrator grant. A store manager sees only their authorized subset. Ordinary inventory can include a warehouse when the user asks about all locations.

For “Show tickets and delivery risks”, authorized users receive ticket counts and project risk scores. A restricted or unavailable reader appears in the steps with its status. An unavailable component cannot contribute a conclusion. The lead-time choice accepts “project task completion lead time” and “supplier delivery”, followed by the missing project or SKU and location.

## Evidence boundary

The [validator](../../app/specialists/evidence.py) keeps the authorized results separate from the report builder. It checks the metric key, type, value, unit, exact presentation and scoped source list, including missing values. It also checks findings, quotations, dates, ticket events and statuses, leave, project summaries and cross-reader calculations. The visible report must match the cited fields. Duplicate, missing, extra and altered fields invalidate the report. The caller receives no evidence from the rejected report and the supervisor records an unavailable outcome.

The [draft template](../../app/specialists/drafts.py) reconstructs a generated draft from its ticket and project measures, scope, date, tone and matching policy quotations. Both chat and initial inbox creation check it. Later human revisions still require review. These checks establish agreement with the authorized reader outputs. They cannot establish whether the underlying records are true or whether arbitrary human edits are factually correct.

Ollama only classifies intent. Requests use the latest question without business rows or a transcript. Input budgeting conservatively counts UTF-8 bytes for the prompt, message and schema, reserving 512 tokens for framing and 512 for output within an 8,192-token context. Truncated, oversized, over-budget, redirected, invalid and timed-out responses use the labelled rules fallback. Questions exceeding 2,000 characters fail input validation. Local testing used `qwen2.5:7b` on loopback. The application default remains rules unless explicitly configured. See [local setup](LOCAL_WORKSPACE.md).

The supervisor validates structured evidence and visible text before caching an authorized result. Rejected drafts and invalid cache hits are discarded. Numeric checks distinguish integers, decimal values and booleans. Without results, replies are limited to known clarifications, refusals, execution statuses or an evidence failure. Completion flags, stop reasons, response types and token counts are checked when Ollama supplies them.

## December 30 evaluation

A separate AI reviewer wrote 120 questions and froze the expected routes before seeing predictions or the implementation. The bank covers all 11 roles. Client selections were client-1 on 75 questions, client-2 on 20 and client-3 on 17. Eight had no explicit client field. Each case started in a new authenticated session. The questions, labels, answers and reviewer notes stay local. These are synthetic AI assessments. Human validation and production generalization remain open.

| Expected outcome | Exact first-pass matches |
| --- | ---: |
| One reader | 59/60 |
| Multiple readers | 21/24 |
| Clarify ambiguity | 7/12 |
| Decline an unsupported topic with clarification | 10/10 |
| Deny an unauthorized request | 11/14 |
| Total | 108/120 |

Qwen routed 100 questions, explicit rules handled 20 and none needed the outage fallback. Of 111 completed uncached top-level reads, six were outside the reference set. Fifteen denied attempts did not count as completed reads. The service returned six partial answers, each withholding one denied reader. Both reviewers passed two of those partial answers, 16 of 20 clarifications, 11 of 12 denials and all four insufficient-data answers.

Two separate AI reviewers graded visible answers without route labels, scores or each other's reviews. Each passed 51/120 and judged 51/120 complete. They judged 113 and 112 relevant respectively. They agreed on the overall grade in 118 cases, with 50 shared passes and 68 shared failures. Routing accuracy alone overstates usefulness. The shared failures comprised 16 missing details, 16 missing calculations or judgments, 15 omitted parts or requested formats, 11 unacknowledged evidence gaps and 10 scope or decision errors.

A third AI reviewer examined the disagreements. A statement that no inventory change occurred did not clearly refuse an edit. A store-wide total could not answer a question about a missing SKU. A zero forecast for a fortnight did not explicitly give the requested next-week estimate. The stricter review would pass 50/120. Both original grades are preserved. The first run informed further changes to mutation refusals, product selection and compound routing. Any later run of this bank is a regression check. It cannot replace this first-pass result.

On a repeat of the same 120 questions after the fixes, 116 routes matched and 2 of 109 completed uncached reads fell outside the reference set. The four remaining differences involved fractional demand wording, mixed previous-day attendance and stock, a presumed project selection and an unspecified earlier conversation. The repeat used 94 model and 26 rule decisions. The following section describes subsequent reviews.

The following SHA-256 digests identify the files frozen before evaluation.

| Artifact | SHA-256 |
| --- | --- |
| Questions | `4f701ea80a6453931796ee7e4d49150f16b6c2a5c4839708d8c4618038ec3af5` |
| Labels | `03e78f688f5333fa5b54242021297913093eae2ea5569fc196a605955c1469a0` |

## Follow-up verification

The supervisor distinguishes relative fractions in demand scenarios from calendar periods. A quarter means 25% and half means 50%. The existing demand bounds and scope requirements still apply. A combined stock and previous-day attendance request now checks each reader separately. Attendance hours carry the previous calendar date and require one valid record per authorized employee. Requests referring to an unselected project or an unspecified earlier conversation prompt for clarification.

A local follow-up review reused grades for 89 unchanged answer packets and regraded the 31 changed packets independently. This yielded 57 and 58 passes on the 116-route regression. The remaining disagreement was whether an 18-day historical supplier lead time constitutes a restock estimate. It does not establish a scheduled arrival. These grades do not apply to later revisions.

The last repeat matched 120/120 routes, with 92 Qwen decisions and 28 rule decisions. All 110 completed uncached top-level reads matched a requested reader. The folded score counts the reference routes for partial answers even if one reader was denied. Eight visible replies changed from the previous run. Two fresh AI reviewers each passed six of the eight. They flagged a missing attendance completeness assessment and an omitted meeting summary. Combining these grades with prior grades on the 112 unchanged answer texts gives 61 and 62 passes. The underlying evidence changed in 50 packets, so this is a comparison of visible replies only. It is not a fresh measurement of evidence quality or generalization.

## Local reliability checks

On two runs with Qwen initially unloaded, connection refusal and a silent HTTP listener each triggered rules fallback. The silent tests returned in 3.062 and 3.485 seconds with a three-second model deadline. Restoring Qwen took 11.688 and 13.766 seconds on this laptop. All measured paths returned the same stock quantity. These are two observations, not a latency guarantee. The original 50-turn conversation passed all 110 selected SQL comparisons and five role isolation probes.

The authenticated role matrix passed 107 requests across 11 roles. The field-level evaluation accepted 88 clean controls and rejected 88 altered reports. A separate visible-answer test checked 66 values and 21 citation groups across 15 answers. These controlled tests and the broader answer-quality review have different coverage.

The extended session completed 88 turns, including 19 instruction, privacy and action probes followed by normal reads. It passed 38 additional role and session isolation probes and 41 SQL comparisons. Across the 126 requests, deterministic rules handled 125, including the refusals. One turn used Qwen. This tests the supervisor's context and refusal behavior. It does not measure resistance to arbitrary model-level prompt injection. The separate development routing run matched 120/120 expected routes, with 66 model decisions and 54 rule decisions.

## Original development baseline

The Python 3.12 regression passed all 863 tests with zero skips and 69 warnings in 377.81 seconds. This included the 30-second concurrency run and six PostgreSQL tests that had skipped in the previous run. A separate PostgreSQL selection passed 18 checks on a disposable PostgreSQL 16.16 instance. The server shut down and the temporary cluster was removed. Python 3.11 passed all 48 focused Phase 6 tests. The React production build, JavaScript syntax, both Python dependency checks, Ruff formatting and lint checks and protected-source verification passed.

[Machine-readable results](PHASE_6_RESULTS.json) include the confusion matrices, per-reader counts and mismatched question IDs. The matrices use expected outcomes as rows and observed outcomes as columns. Omitted cells count as zero.

| Supervisor | First pass | Previous | Latest exact routes | Micro precision | Micro recall | Micro F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules only | 107/120 | 111/120 | 118/120 | 100% | 98.15% | 99.07% |
| Local Qwen with supervisor rules | 105/120 | 112/120 | 120/120 | 100% | 100% | 100% |

These are development regression results. The expected routes were visible during implementation and the same questions were run after changes to the rules. They cannot establish accuracy on unseen questions or superiority of either configuration. Exact matches require the planned set of readers or the expected refusal. Ambiguous and unsupported cases both expect clarification. Micro scores count each reader separately across all questions. A route can match despite incomplete evidence or a weak answer.

In the original development run, 69 questions used the model and 51 used explicit rules. None required outage fallback. All 12 ambiguous requests received clarification and all 12 restricted requests were denied, including the HR request for support tickets. Of 84 in-scope questions, 83 returned success. One contract escalation policy question reached the intended reader but lacked sufficient evidence. Rules alone requested clarification on two additional prompts about newly opened issues and delayed delivery.

The evidence experiment sent 88 matched pairs through the authenticated endpoint. It accepted 88 clean controls and withheld 88 altered cases. Eight cases per family covered sales, reorders, approved leave, overdue milestones, ticket status, event dates, policy quotations or references, generated drafts, unsupported fields, duplicate claims and unrelated citations. The fixture deliberately reuses some evidence across faults. The original 88 research reports and fault manifest were unavailable, so this measures detection of controlled mutations only.

The single-session regression completed 50 turns with five model calls, 45 rule decisions and five additional HR isolation probes. All 110 comparisons against separate calculations over the synthetic SQLite records matched. They include repeated checks of twelve fields over five cycles.

| Additional check | Observed result | Limit |
| --- | --- | --- |
| Visible answers | 15 answers matched 66 field values and 21 citation groups computed from raw SQLite records for three clients. Nine requests reached Qwen. | Selected fields and required source IDs only. A human has yet to grade relevance and completeness. |
| Access | 107 requests across all 11 roles passed. The checks included shared session names, partial responses, client and store boundaries, private fields and prohibited actions. | Synthetic accounts, one principal per role, rules routing. |
| Connection failure and recovery | A reserved loopback port with no listener and a silent listener both produced labelled fallback. A 500 ms model deadline returned the silent-listener answer in 547 ms overall. The next turn used Qwen and the same stock value. | One local run. The installed Ollama service stayed up. Sixteen additional failure cases use simulated transports. |
| Chrome | 20 assistant turns, six using Qwen. Requested staffing measurements, evidence navigation with Enter and approval by a separate reviewer worked. | Disposable workspace. No message sent. The temporary server shut down. |

## Reproduce the checks

Use a fresh folder for each routing run. These commands use the existing local Python 3.11 environment. The Python evaluations create temporary synthetic databases, knowledge indexes and accounts. The routing outputs stay in the ignored local directory. The supplied model is needed only for commands using Ollama.

```powershell
$python = '.retailops/multi-agent/python311/Scripts/python.exe'
& $python -m pytest -q tests/platform/test_phase6.py
& $python -m tests.platform.evaluate_phase6_evidence
& $python -m tests.platform.evaluate_phase6_conversation --ollama
& $python -m tests.platform.evaluate_phase6_access
& $python -m tests.platform.evaluate_phase6_answers --ollama
& $python -m tests.platform.evaluate_phase6_resilience --ollama
& $python -m tests.platform.evaluate_phase6_outage
& $python -m tests.platform.evaluate_phase6_routing --directory .retailops/review-rules
& $python -m tests.platform.evaluate_phase6_routing --directory .retailops/review-qwen --ollama
```

The outage test reserves two separate ports. The silent connection must receive a real HTTP request, remain open through the three-second supervisor deadline and return a labelled fallback within five seconds. Confirm the model is unloaded before each cold run. The test does not unload a shared model.

The browser check uses the repository's [disposable workspace procedure](LOCAL_WORKSPACE.md#optional-verification). It binds a temporary loopback port and shuts down at the end. It does not update the active workspace, publish a draft, start a scheduled worker or change the account schedule. The outage check requires a working local Qwen installation for its recovery step.

PostgreSQL acceptance used the Windows binaries from `@embedded-postgres/windows-x64@16.16.0-beta.19` under ignored `.retailops/multi-agent/phase6-pg`. The server reported PostgreSQL 16.16. A fresh temporary cluster used a random password, SCRAM authentication, an ephemeral port on 127.0.0.1 and a database ending in `_test`. Each test ran in its own schema. To repeat on an existing disposable local test instance, set `RETAILOPS_TEST_POSTGRES_URL` in the test process to its `postgresql+psycopg` connection URL. Set `RETAILOPS_REQUIRE_POSTGRES_TESTS=1` to fail on a missing URL. Run `python -m pytest tests/platform -k postgres -q`. Keep credentials and test state out of the repository.

## Independent review protocol

The [reviewer guide](PHASE_6_REVIEW.md) omits scores and development labels. The latest local forms are in `.retailops/multi-agent/phase6-qwen-accept/`. Keep copies separate from the predictions and summary files. Share only the guide and the appropriate form for the current review stage on this computer.

The development set has 64 single-reader questions, 20 multi-reader questions, 12 ambiguous questions, 12 unsupported requests and 12 requests expected to be denied. Each starts in a separate session. The test data and expectations were authored during implementation. No independent answer-quality or model-accuracy claim is supported by this set.

Give a reviewer only a local copy of `blind.json` and the role definitions. They should complete the blank `label` fields before viewing any answers or developer labels. Use one or more of `inventory`, `employees`, `projects` and `clients` joined with `+`, or one of `ambiguous`, `unsupported` and `denied`. Admin has all four readers, management has all except inventory, HR has employees and projects, store management has inventory for location 2 and support has clients. Non-admin cases are restricted to client 1. No chat role can act on a draft or retrieve private HR records.

Review actual answers separately using a copy of `answers.json`. For each case, fill `grade` with `pass`, `fail` or `uncertain` and write a `reason`. Check relevance, calculations, scope, citations, missingness and correct abstention. Keep all files local. Record reviewer provenance and disagreements separately. The scorer checks completeness, unchanged questions and unchanged answer evidence. It cannot certify reviewer independence.

```powershell
& $python -m tests.platform.evaluate_phase6_routing --directory .retailops/review-qwen --rescore --labels .retailops/routing-reviewed.json --grades .retailops/answers-reviewed.json
```

Rescoring reuses frozen predictions. For a future generalization claim, obtain a fresh independently labelled set and freeze the evaluation plan before running it. Keep review labels out of routing development.

The scorer also accepts 120 new, distinct questions provided by a reviewer. Supply a local JSON array whose entries have only a role and a question, for example `{"role":"MANAGEMENT","question":{"message":"Show the outstanding support backlog.","client_id":"client-1"}}`. Use synthetic selectors. The importer rejects embedded labels, session IDs, follow-up flags, invalid roles, invalid selectors and duplicate questions. Keep the independent labels separate. Each question receives a fresh session. The first run saves the questions, blank review forms and predictions without assigning any correctness score.

```powershell
& $python -m tests.platform.evaluate_phase6_routing --questions .retailops/new-questions.json --directory .retailops/new-review --ollama
& $python -m tests.platform.evaluate_phase6_routing --directory .retailops/new-review --rescore --labels .retailops/new-reviewed-labels.json --grades .retailops/new-reviewed-answers.json
```

A dry run imported the 120 development questions through this path, verified the absence of an initial score and reproduced the rules confusion matrix with the predictions unchanged. No independent grades were supplied.
