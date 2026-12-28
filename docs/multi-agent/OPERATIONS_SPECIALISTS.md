# Employee and Project specialist tools

The [Employee and Project agents](PHASE_4.md) use separate read-only connections, permissions, request schemas and execution methods. They share the calendar calculation. The application calls them through authenticated specialist routes and the LangGraph supervisor. Only the Employee agent receives the HR key. The original `Operations` Python entry point delegates to the two agents for compatibility with earlier scripts.

## Setup and recovery

Validate the candidate with `python -m app.data_gen validate` as described in [SYNTHETIC_WORLD.md](SYNTHETIC_WORLD.md). Configure `RETAILOPS_CANDIDATE_DATABASE`, its verified **file** SHA-256 in `RETAILOPS_CANDIDATE_SHA256`, and `RETAILOPS_CANDIDATE_CLIENT_GRANTS` in trusted local server configuration. Client grants map authenticated principal IDs to candidate IDs such as `client-1`; legacy store IDs do not implicitly grant client access. Do not put tokens, keys, or private data in Git.

The reader opens SQLite with `mode=ro` and `query_only`, checks migrated schema/provenance at startup and rechecks the file hash before each request. A missing file is never created. A changed file returns an unavailable response until an operator validates a replacement and explicitly changes the pin. Every result includes `source: SYNTHETIC`, `as_of` and the logical `snapshot_fingerprint`. The capacity calendar starts on the snapshot's `as_of` date. The local workspace creates a dated snapshot with operations evidence.

For the optional private HR endpoint only, set `RETAILOPS_CANDIDATE_PRIVATE_KEY` to the same private 32-byte hex key used to seed this candidate. This key is independent of password/JWT keys. With no key, aggregate/project calls work and private reads return 503. Wrong keys or malformed encrypted payloads also fail closed. Do not create a replacement key to recover existing ciphertext. Restore the matching key and validated candidate from a verified local backup. A bad key length fails startup. Disabling candidate configuration disables these endpoints; it does not delete or migrate any data.

## Role and scope boundaries

| Operation | Permitted roles | Additional checks |
|---|---|---|
| Workforce aggregates | ADMIN, HR_ADMIN, HR_USER, MANAGEMENT | Explicit principal-to-client grant except ADMIN; selected project must belong to client |
| Project evidence | ADMIN, MANAGEMENT, HR_ADMIN, HR_USER, ANALYST | Same client/project checks |
| Individual encrypted contact/salary fields | HR_ADMIN only | Explicit client grant; employee must be linked by an assignment in selected scope |
| Model tool catalog | Same aggregate/project rules | Private mode and employee selection are excluded from its schema and rejected at runtime |

ADMIN's broad client access does **not** grant individual HR-field access. TEAM_LEAD/EMPLOYEE lack a trusted identity-to-project bridge for this new dataset, so these tools deny them instead of inferring permissions. Inventory retains its separate action/client/location checks. Every reader enforces authorization internally; hiding UI controls is not the authorization boundary.

`POST /api/specialists/employees` accepts:

```json
{"client_id":"client-1","project_id":"project-1","mode":"aggregate"}
```

Omit `project_id` for all linked consultants within the permitted client. This remains a client roster, not the entire firm's employees. Explicit private access adds `"mode":"private","employee_id":"employee-005"`; it is a direct HR route, never an LLM tool. `POST /api/specialists/projects` accepts `client_id` and `project_id`. Extra SQL, role, or scope fields are rejected. Successful responses use `Cache-Control: no-store`.

### Company staffing and calendars

An ADMIN can request `{"mode":"company"}` at the employee endpoint. This direct, audited aggregate excludes private fields and stays outside the model catalog. It checks the dated staffing plan against all employee and assignment IDs, including employees without assignments. A missing or inconsistent plan makes the company request unavailable. The company view reports available hours after capping each person's combined commitments.

Each approved week must cover every selected assignment exactly once and match its project, employee and dates. A missing week is omitted. Attendance requires one dated record per person per day over the preceding 30 days. Missing attendance leaves recorded hours unknown. For snapshots declaring operations evidence, every work calendar must cover all seven forecast days and reference the employee's leave records. Count overlapping approved leave once per person and working day, excluding holidays and weekends. Legacy snapshots assume weekdays with no declared holidays.

## Calculations and missing evidence

Employee outputs include roster counts, skill counts, recorded onboarding completion, recorded attendance hours, current scoped allocation, scoped unallocated hours, a seven-day capacity calendar and project skill coverage. Each field/row references source IDs. Monday–Friday capacity is weekly hours divided by five; approved leave removes those days. Assigned capacity is capped at declared capacity before subtracting leave. Over-allocation is reported only as current allocation pressure, never as burnout or employee performance. Missing calendar observations for any linked employee make aggregate leave-adjusted capacity unknown.

Client queries exclude other-client commitments. Scoped unallocated hours therefore do not establish company bench capacity. Attendance is presence, not productivity. Actual utilisation, company bench cost, full-year leave balance, sustained burnout and attrition risk remain null because the candidate lacks complete inputs or labels. No employment decisions are automated. Salary/contact values are decrypted only for the separate scoped HR read and are never included in aggregate results or audit payloads.

Project outputs include project identity, sprint history, milestones, blockers, mean completed points per recorded sprint, task lead time, scope-added fraction, risk register, latest-sprint burndown and leave-adjusted assigned capacity. Task lead time uses opening-to-closing dates; cycle time uses recorded starts and closes. Missing or invalid starts on completed work leave the mean cycle time unknown. Task history includes dated openings, starts, blocks, closures and reopenings. Burndown removes points on the first closure, restores them on reopening and removes them on final closure. Cycle time includes elapsed time between first start and final closure. Anchored refreshes preserve project, sprint and milestone dates. Team size counts distinct assigned people and planned weekly allocation sums their assignments before absences. Remaining sprint equivalents divide recorded unfinished story points by mean velocity; they are an assumption-based planning ratio, not a promised completion date. Missing tasks/sprints never produce a fabricated zero burndown.

The fixed RAG rule is red for highest recorded open-risk probability × impact of at least 3; amber for at least 1.5, a capacity shortfall, overdue tasks or overdue milestones; otherwise green. It requires tasks, sprints, risk records, assignments, staff, calendar observations and planned required hours. Missing required evidence yields `insufficient_data` and null RAG. A recorded closed risk can establish no current open risk; absence of risk records cannot.

Method suggestions require recorded signals: scope additions of at least 20% suggest reviewing shorter Scrum iterations; explicit mixed delivery suggests Hybrid; explicit fixed scope/date suggests Waterfall or V-model when verification requirements are also recorded; support/steady-flow work or at least 25% blocked tasks suggests Kanban. Otherwise an existing recorded Scrum method is retained, or the suggestion is unknown. The current seed does not contain all these optional planning signals; tests use separate adverse/extended fixtures. Kanban WIP proposals are bounded by roster size and three tasks, and require review. Retrospective and blocker/scope-review suggestions quote the recorded work without assigning causal credit or cutting scope automatically.

An approved INR review for the snapshot date must list the exact project task set. Service and platform costs must sum to the recorded actual cost (AC). Amounts are in paise. Planned value (PV) sums work-package baseline costs due by the snapshot date. Earned value (EV) credits the full baseline cost of completed tasks only. SPI divides EV by PV and CPI divides EV by AC. Missing evidence or a zero denominator leaves the dependent measure unknown. COCOMO II and defect density remain unavailable. These are engineering calculations over planted scenarios, not learned model accuracy. Result confidence stays null. `success` means the minimum evidence for this tool is available, not that every optional metric is known.

## Audit and model boundary

The application registry exposes `inventory`, `employees` (aggregate), `projects` and `clients` with distinct argument schemas. An authenticated context supplies identity, role and store grants. The optional model selects topics. It cannot select private HR fields.

Every registry execution records authenticated actor, request/session, tool, source record IDs, elapsed time and success/insufficient/invalid/denied/unavailable status in the local audit chain. Private and company reads use the direct employee endpoint with the same audit wrapper. HTTP bodies rejected before dispatch receive normal request-status logging; registry validation errors receive tool audit events. Private reads record accessed **field names**, not values. Audit failure withholds the response. The old audit schema requires numeric confidence and stores zero for these events; that is not a calibrated accuracy score. The source result retains null confidence. Direct calculation methods are internal and do not append audit independently; the supervisor must use the audited registry. Local hash chaining is tamper-evident, not proof against an administrator controlling both log and stored anchor, and is not distributed audit storage.

## Verification and remaining scope

Tests use real migrated SQLite candidates and actual authenticated encryption. They cover arithmetic, per-role/client/project denials, no PII in aggregates/model tools, malformed/wrong-key private data, private access audit, missing evidence, snapshot changes, strict request schemas, API authentication, citation resolution and audit-failure withholding. A fresh-process test guards against optional model registration breaking legacy website startup. See [STATUS.md](STATUS.md) for exact results and logs.

The [Phase 4 checks](PHASE_4.md) also exercise the browser and a local PostgreSQL migration and restore. Deployment verification remains separate.
