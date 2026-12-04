# Limits and uncompleted work

## Research limits

- Only six authored short source documents, 12 positive queries and two negatives support retrieval quality numbers. There is no held-out production distribution or independent annotator. Each source fits one chunk.
- The 16-document policy corpus and 54-document integrity constructions are controlled synthetic probes, not production data.
- Counterexample tests show a possible failure, not attack prevalence. The 42 protected-field cases are seven disturbance types crossed with six texts, not 42 independent attack techniques.
- Twenty timing repetitions do not multiply the number of unique queries. All timing is warm, serial and local; direct retrieval precedes each pipeline timing. No cold start, concurrency, throughput, model cost or generation latency is measured.
- Authorization is studied at the returned-hit boundary. No generated-secret leakage rate is reported.
- The security assumption excludes key compromise, malicious signers, application replacement and compromised authentication. Authorized poisoned content can still be signed.
- Embedding values, index structure, missing documents and latest-version semantics are outside the signed payload. Older signed evidence can be replayed. The audit runtime has no independently persisted restart anchor.
- Agent count is architectural context. No single-agent versus multi-agent advantage was tested; no fabricated baseline is included.
- Literature search was focused rather than systematic. Preprint records are identified as such. Prior studies were not reproduced.

## Work not executed and exact reasons

| Work | Status / reason | Smallest legitimate next step |
|---|---|---|
| Independent retail accuracy benchmark | No labelled real or held-out policy corpus supplied | Have a domain expert author fresh questions, negatives, relevance and policy-validity labels before tuning |
| Live LLM groundedness / prompt-injection evaluation | Core measured path is extractive; no live generation run or designated production model | Predefine a model and generation/adaptive-attack protocol, then evaluate separately |
| Scaling and concurrent deployment | Current evaluation uses one local machine and small corpora; production load profile absent | Fix workload sizes and concurrency, record retrieval plus audit growth costs |
| Full-workbook reconciliation | Source sales/employee workbooks mentioned in historical documents were not supplied as paper inputs | Supply approved source workbooks with distribution permissions |
| Original literature-review audit | Separate prior literature manuscript/bibliography not supplied | Compare it against the verified source dossier if supplied later |
| Prism in-app compilation | No Prism editing session available; local standard LaTeX compilation used | Import the packaged project and select XeLaTeX; verify font availability |
| Acceptance/submission checks | Author information, originality declarations and permissions unconfirmed; conference instructions inconsistent | Authors verify CMT track, anonymity and current organizer instructions |

No pending experiment has a fabricated score or plot. No application feature was added to improve the measured results. `submission_readiness.md` separates artifact completion from conference submission readiness.
