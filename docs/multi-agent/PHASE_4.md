# Phase 4 verification guide

[FastAPI startup](../../app/main.py) creates three independent Python agents for the synthetic workspace. Each owns a read-only database reader, its client grants and a typed `run(context, query)` method. [Registry](../../app/specialists/registry.py) binds each name to its own instance. The [LangGraph supervisor](../../app/specialists/supervisor.py) can invoke one agent or run several in parallel. The existing Client Relations agent remains available for client questions.

Each agent performs deterministic calculations. With Ollama enabled, the supervisor can use a local model to classify questions. The supervisor constructs answers from authorized records and verified calculations. It never sends private HR fields to the classifier. The three agents share an application process and a snapshot date. They do not require three running language models.

## Try each agent

Use a configured [local workspace](LOCAL_WORKSPACE.md) and a synthetic administrator account for this example. In Assistant, select client-1. For each question, check the execution list, open **All measurements** and inspect **Records and limitations**. Select the indicated project or inventory item.

| Agent and endpoint | Selection | Question | Evidence to expect |
|---|---|---|---|
| [InventoryAgent](../../app/specialists/inventory.py) · `POST /api/specialists/inventory` | sku-001, location-2 | Show the promotion forecast | Promotion forecast, 28 daily sales records and 14 daily stock projections |
| [EmployeeAgent](../../app/specialists/employees.py) · `POST /api/specialists/employees` | project-1 | Show attendance and allocation history | Recorded hours, approved allocation weeks and a seven-day capacity calendar |
| [ProjectAgent](../../app/specialists/projects.py) · `POST /api/specialists/projects` | project-1 | Show earned value and cycle time | Reviewed costs, task events, cycle time and sprint burndown |
| Supervisor · `POST /api/supervisor/chat` | project-1, sku-001, location-2 | Inventory, workforce and project risks | Three separate execution steps with scoped evidence for each result |

**Access boundaries.** A store grant is required for non-admin inventory access. Client grants and agent roles are checked again on cached reads. The project agent selects only an employee ID and declared capacity from employee records. It also uses scoped assignments, leave and calendar observations. Only the Employee agent accepts the HR key. Individual private records require an HR_ADMIN with a scoped assignment. Company-wide headcount and unassigned capacity require ADMIN and a verified staffing plan. Both operations use the direct employee API and are excluded from chat.

## Checklist and evidence

The first section covers the 30 existing capabilities. The second covers the 15 additions. The test files below contain the executable checks. Several calculations use the same fixture and test.

### Existing capabilities

| Area | Capabilities | Where to verify |
|---|---|---|
| Inventory · 1–4 | Item and portfolio queries, stock balances, ABC/XYZ classes, demand forecast | [Item and portfolio tests](../../tests/platform/test_inventory_specialist.py) and [raw SQL comparisons](../../tests/platform/test_phase4.py) |
| Inventory · 5–8 | Safety stock, reorder point, supplier lead time, stockout identification | [Inventory calculations](../../app/specialists/inventory.py) and the positive and zero unmet-demand fixtures |
| Inventory · 9–12 | Demand changes, 14-day projections, product history, client and store restrictions | [Scenario tests](../../tests/platform/test_supervisor_portfolio.py), [inventory tests](../../tests/platform/test_inventory_specialist.py) and [projection checks](../../tests/platform/test_phase4.py) |
| Employee · 1–3 | Employee retrieval, availability, skills | [Scoped employee tests](../../tests/platform/test_operations_specialists.py) and [supervisor acceptance](../../tests/platform/test_phase4.py) |
| Employee · 4–6 | Attendance, leave, capacity | [Calendar calculations](../../app/specialists/workforce.py) and [attendance reconciliation](../../tests/platform/test_phase4.py) |
| Employee · 7–9 | Staffing summaries, authorized private HR retrieval, employee evidence | [Role and field checks](../../tests/platform/test_operations_specialists.py), [company endpoint](../../tests/platform/test_phase4.py) |
| Project · 1–3 | Performance, sprint results, velocity | [Velocity and burndown tests](../../tests/platform/test_operations_specialists.py) |
| Project · 4–6 | Status classification, team allocation, capacity | [Independent risk and allocation checks](../../tests/platform/test_phase4.py) |
| Project · 7–9 | Risk identification, task history, project evidence | [Risk and event checks](../../tests/platform/test_phase4.py), [portfolio responses](../../tests/platform/test_supervisor_portfolio.py) |

### Phase 4 additions

| Agent | Requirement | Check |
|---|---|---|
| Inventory | Promotion-aware forecast | Remove the simulated uplift from the training window and apply it to scheduled future dates. Verify a known 164-unit example. |
| Inventory | Supplier calculations | Check on-time, defect-free and P90 lead time. Exclude inconsistent deliveries and fall back to the quote when necessary. |
| Inventory | Unseen simulation seeds | [Reproduce the benchmark](INVENTORY_SPECIALIST.md#phase-4-forecast-comparison) across 3,456 windows. The simulator's promotion rule is known. |
| Inventory | Historical comparisons | Recalculate consecutive 7, 28 and 56 day changes in sold units and net revenue directly from daily records. |
| Employee | Company workforce | Verify all 48 synthetic employees, including nine without assignments. Deny other roles. |
| Employee | Holidays | Check the weekday closure on December 25 in the December 23 fixture. |
| Employee | Overlapping leave | Count one absence per person per working day, excluding holidays and weekends. |
| Employee | Allocation history | Reconcile four approved weeks. Omit an incomplete week. |
| Employee | Capacity verification | Compare Employee and Project hours. Verify a 56-hour assignment cannot add hours beyond the employee's declared capacity. |
| Employee | Missing timestamps | Withhold affected totals for missing attendance dates, invalid leave or incomplete calendars. |
| Project | Task events | Check opening, work start, blocking, closure, reopening and final closure. Verify dates remain fixed across anchored refreshes. |
| Project | Cycle time | Compare start-to-final-close durations against the fixture. Withhold the mean if a completed task lacks its start. |
| Project | Cost evidence | Require a dated, approved INR review, exact task coverage and matching service and platform costs. |
| Project | Earned value | Verify planned, earned and actual amounts in paise, plus SPI and CPI. Suppress unsupported measures. |
| Project | Delay and risk | Test overdue tasks, milestone dates, capacity and the red, amber and green thresholds. Withhold ratings for invalid evidence. |

## Local verification on the phase-4 branch

| Run | Result |
|---|---|
| Platform and foundation with PostgreSQL required | 380 passed, including 19 Phase 4 cases and six live PostgreSQL checks |
| Remaining Python suites with a 15-second concurrency test | 413 passed |
| Node test runner | 16 passed |
| Connected browser workspace with synthetic operations evidence | 26 checks passed, including one independent query per Phase 4 agent |
| Ruff, packaged workspace files and branch scope | Passed |

The two Python runs cover separate test directories. These are local results using synthetic inputs. They do not establish hosted CI status, live Ollama routing accuracy or production readiness.

## Reproduce the checks

Run from the repository root with development dependencies installed.

```sh
python -m pytest tests/platform/test_phase4.py tests/platform/test_inventory_specialist.py tests/platform/test_operations_specialists.py -q
python -m app.specialists.evaluate_forecast
python -m pytest tests/platform tests/foundation -q
npm run build:workspace
node scripts/check_workspace.cjs
```

The browser script requires Playwright and Chrome or the configured Chromium channel. The [browser checks](../../scripts/workspace_phase4_checks.cjs) use a disposable server and the rules router. For full PostgreSQL verification, use a disposable loopback database ending in `_test`, set `RETAILOPS_TEST_POSTGRES_URL` for that process and set `RETAILOPS_REQUIRE_POSTGRES_TESTS=1`. The [round trip](../../app/data_gen/portability.py) compares the full agent outputs before migration, on PostgreSQL and after restoration.

Older snapshots can lack work calendars, approved costs, blocked dates or reopenings. Those events are never imputed. New synthetic snapshots with operations evidence include the expanded timeline. All forecasts and risk ratings are decision support for synthetic data. No order or staffing change is executed.
