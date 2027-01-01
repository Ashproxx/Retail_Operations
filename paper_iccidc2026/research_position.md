# Research positioning

## Candidate titles

1. **Authorization and Evidence Integrity in a Retail Retrieval Pipeline: An Implementation-Based Ablation Study** (selected).
2. Separating Access Control, Authenticity, and Freshness in Retail Retrieval-Augmented Systems.
3. Reliable Evidence Boundaries for a Local Multi-Agent Retail Assistant.

## Precise problem

A retail assistant must distinguish evidence that is relevant, evidence a principal may access, evidence unchanged since trusted ingestion, and evidence that is current. Vector similarity, unkeyed digests and an iterative retrieval loop each address only part of this problem. Determine what the existing implementation actually enforces and what its controls cost on a small, reproducible workload.

## Questions

Main RQ: Which evidence-boundary guarantees are enforced by this retail implementation, and how do those controls affect evidence availability and service-level latency?

- RQ1: Does server-side authorization prevent forbidden role/store requests from reaching retrieval and returning evidence?
- RQ2: Does an independently keyed manifest reject corrupted content/provenance that self-consistent SHA-256 hashes accept?
- RQ3: Does iterative lexical coverage gating improve evidence return over one pass when semantic retrieval finds the relevant source?
- RQ4: What remains outside the integrity boundary, including embeddings, old signed revisions and audit rollback?

## Contributions, with limits

1. A source-traced decomposition of one functioning retail system into relevance, authorization, payload authenticity and freshness boundaries. Evidence: implementation table and architecture.
2. Executable policy and integrity ablations using the actual Chroma, embedding, authorization and signing code. Evidence: `scripts/evaluate.py`, raw CSVs and source hashes.
3. A measured negative result: perfect rank-one retrieval on the tiny authored fixture does not imply complete evidence return, and extra retrieval passes provide no coverage gain here. Evidence: per-query traces and one-pass ablation.
4. Explicit counterexamples to overbroad security claims: embedding mutation, old-version replay, and audit truncation/rewrite without an independent anchor. Evidence: `integrity.csv`, `boundaries.csv`.

These are applied evaluation and artifact contributions. RBAC, HMAC, permission-aware retrieval, provenance and bounded agent orchestration are prior knowledge. This study does not establish a new cryptographic primitive, a new learning algorithm, or priority for authorization-first RAG.

## Gap relative to prior work

| Prior approach | Existing knowledge | Relationship to measured project | Remaining scope |
|---|---|---|---|
| Lewis et al., RAG | Neural retrieval conditions language generation | Local vector lookup is related; measured output here is extractive | No generated-answer comparison |
| ReAct; AutoGen | Tool-using reasoning / conversable agent composition | Retail dispatch is deterministic and serial | No autonomous-agent benchmark or benefit claim |
| Self-RAG | Learned reflection controls retrieval and generation | Retail uses fixed overlap gates; ablation isolates their cost | No learned critic or trained retriever |
| Arceo and Narsing, 2026 | Tenant gating and server-side orchestration already evaluated | Closest prior work; retail tests additionally separate payload MACs from index/freshness guarantees | Different scale, models, threat setup; numbers cannot be ranked across studies |
| Bhatt et al., 2025 | All participants must be authorized for used content | Project represents one principal/session | No multi-participant information-flow enforcement |
| PoisonedRAG | Ingested knowledge may steer generated answers | Keyed manifests address unauthorized post-ingestion changes | Trusted malicious ingestion and semantic poisoning remain possible |
| CaMeL; AgentDojo | Policy-enforced data flow / adversarial agent evaluation | Retail separates optional drafting from operational control | No comparable adaptive prompt-injection test |
| RAGAs | Retrieval and answer evaluation are distinct | Separate rank success, evidence return and abstention | No LLM judge or faithfulness score |
| HMAC; W3C PROV | Authentication and provenance representations | Standard MAC plus lightweight metadata | No confidentiality, non-repudiation, freshness or full PROV graph |

## Smallest legitimate improvements

A stronger paper would use independently authored held-out policy queries and a substantially larger, multi-store corpus. A stronger system would need a trusted latest-version head and index/completeness protection if those are requirements. Those additions were not made because altering the system under study would invalidate a description of the supplied implementation.
