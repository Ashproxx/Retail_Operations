# Client Relations and draft review

This Phase 5 backend extends the existing application with `POST /api/specialists/clients` and a dedicated draft inbox API. It uses the pinned synthetic candidate, existing authenticated context and the shared specialist registry. It does not activate a new dataset, add a second website, send communications or connect a hosted model. The workspace exposes the agent through Assistant and the review inbox.

## Evidence and retrieval

Client queries support `overview`, `ticket`, `ticket_history`, `agreement_history`, `meetings`, `faq` and `weekly_report`. Requests require `client_id`; project reports additionally require `project_id`, both ticket modes require `ticket_id`, and FAQ mode requires `question`. Unknown fields, raw SQL and client-supplied roles are rejected. ADMIN can inspect all candidate clients; MANAGEMENT, SUPPORT_AGENT and ANALYST require an explicit `RETAILOPS_CANDIDATE_CLIENT_GRANTS` entry. HR-only roles are denied. Project reports independently invoke the audited Project tool, whose role checks can reject a SUPPORT_AGENT even when support tickets are permitted.

Ticket responses include scoped counts, fixed keyword categories, recorded priorities, suggested overdue escalation, date-precision SLA offsets and pages of ticket evidence. `limit` is 1–100 and `offset` is nonnegative; totals cover all scoped records. A frozen snapshot makes this pagination stable. At initial generation client-1 has 30 open tickets, 28 overdue before the snapshot date, and one due on that date. These facts do not establish measured customer sentiment, root causes, real contractual violations or model accuracy. Dates use the candidate's `as_of`, not the computer clock. No hour-level SLA timer is inferred from day-only records.

Legacy snapshots have nine documents. The expanded dataset produces 22 indexed chunks from six agreements, seven policies, three meeting records, three SOPs and three example emails. Each client has one SOP and one example email regardless of its number of revisions. Sample emails are labelled examples, not communication history. The index reuses `app.rag` ingestion, chunking, Chroma storage and bounded extractive retrieval. Embeddings use deterministic token hashing with a pinned identity; this is an offline lexical baseline, not a pretrained semantic model. No download, paid API or model-provider request is required. Chroma telemetry is disabled by the existing store configuration.

Returned chunks must exactly match a manifest reconstructed from the pinned candidate and bundled sample text, including client, version, source and content. Recomputing a tampered chunk's digest or altering its client metadata does not make it trusted. Retrieval filters the authorized client before selecting evidence and verifies it again afterward. Quoted text is source data, never executable instructions. The model tool catalog has no save/approve/send operations. This tests retrieval/tool boundaries; it is not evidence that a future generative model passes a full prompt-injection evaluation.

FAQ output returns exact source quotations or `insufficient_data`; it does not invent a policy answer. Missing configured index paths return an unavailable error without creating an index. A missing index configuration leaves FAQ evidence insufficient while ordinary ticket/project reads still work. Every result carries synthetic provenance, date, logical fingerprint, claim references and null uncalibrated confidence.

Weekly-report drafts reuse cited Project metrics and identify them as snapshot context. Mean recorded sprint velocity is not mislabelled as velocity measured during the reporting week; a separate ticket count covers the preceding seven calendar days. Neutral, warm and formal presets change only the opening wording. Ticket drafts attach retrieved excerpts as **reviewer notes**, separate from proposed client wording. No resolution date, actual delivery, meeting decision or causal effect is invented.

## Local setup

Run from the repository with a separately validated candidate. Never point the inbox at the existing live or planning database. The dedicated inbox reuses the planning store's transaction, revision, receipt and backup infrastructure, with a purpose marker and its own file. It does not add tables to the candidate or change Alembic revisions.

```powershell
$candidatePath = '.retailops/multi-agent/apparel-v1-20261201.db'
$candidateHash = (Get-FileHash -LiteralPath $candidatePath -Algorithm SHA256).Hash.ToLowerInvariant()
.venv/Scripts/python.exe -m app.specialists index-documents --database $candidatePath --sha256 $candidateHash --directory .retailops/multi-agent/client-knowledge-v1
.venv/Scripts/python.exe -m app.specialists init-inbox --inbox .retailops/multi-agent/client-inbox.db
.venv/Scripts/python.exe -m app.specialists check-inbox --database $candidatePath --sha256 $candidateHash --inbox .retailops/multi-agent/client-inbox.db
```

`init-inbox` refuses any existing target, including an existing valid inbox, rather than silently adopting or overwriting it. If already initialized, use `check-inbox`. Startup and reads never initialize an inbox. Indexing is repeatable for the same sample version; changed candidate snapshots get distinct Chroma collections. The supplied file hash must come from a validated candidate, not from an arbitrary file selected just to bypass a mismatch.

Set the existing candidate path/hash/grants and additionally:

```powershell
$env:RETAILOPS_CANDIDATE_KNOWLEDGE_DIR = (Resolve-Path .retailops/multi-agent/client-knowledge-v1).Path
$env:RETAILOPS_CANDIDATE_INBOX_DATABASE = (Resolve-Path .retailops/multi-agent/client-inbox.db).Path
```

Use the normal application launcher after inspecting existing processes. No server or active configuration was changed during this checkpoint. The acceptance inbox described in STATUS.md is a separate synthetic test artifact, not a real approval or a configured production inbox. The daily generation worker remains independent and still requires the computer to be running.

## Review workflow

| Endpoint under `/api/specialists/clients/drafts` | Behavior |
|---|---|
| `POST` | Persist a generated, evidence-backed draft with `operation_id` and a non-FAQ `query` |
| `GET ?client_id=...` | Scoped history of created drafts, newest first, with bounded cursor pagination |
| `GET /{id}` | Read the current authorized draft/review state |
| `GET /{id}/history?after=0&limit=25` | Read immutable revisions after the supplied version |
| `PATCH /{id}` | Author edits a pending draft with operation ID, expected version, subject/body and reason |
| `POST /{id}/review` | Approve, reject or withdraw the exact expected version with a reason |

ADMIN, MANAGEMENT and SUPPORT_AGENT can create drafts in their authorized client scope. Only the author can edit or withdraw a pending draft. Approval/rejection requires ADMIN or MANAGEMENT **and a different principal from the author**. ANALYST is read-only. There is no send endpoint, transport hook, background mail task, recipient lookup or automatic outbound action. Even an approved draft retains `delivery_status: not_sent`. Saving and reviewing are explicit HTTP user commands, excluded from the model tool catalog.

Decisions are terminal for that draft. Further wording requires a new draft and review; an approved draft cannot be edited in place. Human edits are labelled `human_edited` and preserve the original generated evidence separately. Text edited by a person is not reclassified as model-verified or automatically checked for factual correctness. The reviewer must inspect wording, snapshot date and evidence.

Every mutation requires a UUID operation ID. Retrying identical input by the same actor returns the original receipt without another revision; changing input under the same ID returns 409. Receipts contain the original response, so reload the current draft after a delayed retry rather than treating its earlier status as current. Revoked scope/role is checked before replay. A stale expected version or simultaneous conflicting review returns 409. Transactions use SQLite's immediate writer lock; this is a local single-database design, not a distributed approval service.

Draft-list pages return `snapshot` and `next_before`. Carry both into subsequent requests; newly created drafts will not shift the selected list. Existing drafts' current review state remains current. Creation history is also the per-client draft communication history; sample emails and approved drafts are never labelled as sent communications.

## Audit, backup and recovery

Each mutation atomically writes the current record, an immutable hash-linked revision containing actor/reason/evidence, and an idempotency receipt. UPDATE/DELETE triggers protect revision history, and record deletion is blocked. Startup verifies revision hashes and equality between current records and their latest revision. The shared global file audit receives a `prepared` event before commit; if that append fails, the database mutation rolls back. A file event can survive a later database commit failure, so **transactional inbox history is the authoritative committed record**, not the prepared file event. Replays are labelled separately. Global audit records source IDs without draft bodies or retrieved quotations.

These protections are tamper-evident application controls, not a defence against an OS administrator replacing the database and every trusted anchor. Keep files and backups private; human-edited communication bodies can contain confidential text. No raw draft text is sent to external tracing or model services.

```powershell
.venv/Scripts/python.exe -m app.specialists backup-inbox --database $candidatePath --sha256 $candidateHash --inbox .retailops/multi-agent/client-inbox.db --destination .retailops/multi-agent/client-inbox-backup.db
```

The backup command uses SQLite's consistent backup API, checks SQLite integrity/FKs, refuses existing destinations, and verifies the copied revision history. Recover to a **new** path, validate it with `check-inbox`, then explicitly point configuration at that verified file. Preserve the candidate, its validated hash, client grants and the inbox together. The sample document index can be rebuilt from the matching candidate and sample-code version. Do not restore only current rows while losing history/receipts. Backups of different logical times must not be represented as an atomic snapshot of multiple active databases.

## Acceptance and remaining work

Focused tests use real Chroma, actual SQLite transactions and the generated candidate. They verify scoped retrieval, exact quotations, persistence/reindexing, rehashed-content and forged-scope rejection, missing answers, ticket/SLA arithmetic, nested project permissions/citations, model-tool exclusion of approval, two-person review, stale/repeated/concurrent requests, audit-failure rollback, immutable history, cursor pagination, backup/restore and HTTP auth/no-store behavior. The fresh-process startup regression remains covered.

### Phase 5 verification

The original 15 capabilities are covered by [client and inbox tests](../../tests/platform/test_client_relations.py), [supervisor tests](../../tests/platform/test_supervisor_portfolio.py) and the [browser workflow](../../scripts/check_workspace.cjs). They cover scoped information, tickets, SLA dates, overdue detection, indexing, retrieval, citations, source validation, client grants, weekly reports, draft creation, version history, approval and rejection, independent review, and denied document access.

| Added capability | What is checked |
|---|---|
| Expanded ingestion | [Generation](../../app/data_gen/client_evidence.py) adds dated records when `--operations-evidence` is enabled. [Indexing](../../app/specialists/knowledge.py) validates metadata and rejects empty text, duplicate identities and missing owners. |
| Meeting summaries and actions | `meetings` extracts the recorded summary and checkbox items with owner, due date, recorded completion and source line. A project selection narrows the results. Future minutes and invalid dates cannot create tasks. |
| Conflicting policies | [Clause matching](../../app/specialists/client_documents.py) checks all eligible client records before ranking. The parser recognizes sentence and list boundaries and compares clauses without a trailing period. Disagreement blocks an answer even if Chroma lacks one source. |
| Expired policies | The start date is inclusive and the expiry date exclusive. Future records are ignored. A historical match alone returns a warning and no answer. |
| FAQ accuracy | 16 labeled questions across three clients check high-priority response targets, stock mismatch triage, approval, escalation and retention. |
| Unanswerable questions | 17 negative cases cover irrelevant requests, near matches, unsupported terms, instruction text, a conflict and an expiry. |
| Citation validation | For supported policies the agent requests eligible chunk IDs from Chroma within the authorized client and domain. It verifies indexed text and metadata against the pinned snapshot before scoring. Each extract carries the version, revision, chunk ID, hash and zero-based character range within the normalized chunk. The end offset is exclusive. The supervisor compares every quoted claim with its specialist row. |
| Ticket and agreement history | `ticket_history` requires a ticket ID. It links opening to the single dated agreement in force then and reports documented resolution and SLA compliance. Ambiguous or undated terms remain unlinked. `agreement_history` includes earlier revisions, explicitly marked. [Portability](../../app/data_gen/portability.py) compares these views and minutes in SQLite, PostgreSQL and the restored schema. |

All four evidence modes (`faq`, `meetings`, `ticket_history`, `agreement_history`) reject inbox creation. Ticket deadlines always use the recorded due date. Historical agreement terms do not rewrite the SLA.

The [local launcher](LOCAL_WORKSPACE.md) indexes new sources during initialization or manual catch-up. Use the documented backup procedure for an existing workspace. An older snapshot keeps its original evidence until refreshed.

Run the following from the repository root with development dependencies installed.

```sh
python -m app.specialists.evaluate_clients
python -m pytest tests/platform/test_phase5.py tests/platform/test_client_relations.py -q
npm run build:workspace
node scripts/check_workspace.cjs
```

[The evaluator](../../app/specialists/evaluate_clients.py) uses a disposable database and real Chroma. The [acceptance tests](../../tests/platform/test_phase5.py) cover scoped API and supervisor access. [Six additional browser checks](../../scripts/workspace_phase5_checks.cjs) inspect displayed results. The FAQ set measures a fixed synthetic vocabulary. Free-form transcripts, production file uploads, semantic answer accuracy and hour-level SLA observations remain outside these checks.
