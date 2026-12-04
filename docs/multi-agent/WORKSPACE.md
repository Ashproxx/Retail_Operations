# Unified workspace integration

The first React/Vite/Tailwind migration connects the existing daily briefing, supervisor and persistent draft inbox. It uses the same FastAPI process and authentication. `/models` and the HTML root serve this shell only when `candidate_database` explicitly configures the supervisor. Without that setting, existing entry points retain their legacy behavior. This is a partial Phase 7 checkpoint, not a finished PDF or production release.

## Build and run locally

From the repository root, use Node 24 and the pinned lockfile:

```powershell
npm.cmd ci
npm.cmd run build:workspace
```

The generated `web/dist` directory is ignored. Build it before starting a candidate-enabled server; otherwise its entry page returns an explicit 503 build instruction. The existing Python launch/runtime configuration is unchanged. First follow [candidate configuration](SYNTHETIC_WORLD.md), [supervisor settings](SUPERVISOR.md), [draft inbox initialization](CLIENT_RELATIONS.md) and [password sessions](SESSIONS.md). Reuse a running process where appropriate; inspect ports/processes before starting one. Keep a separate runtime database, audit directory and inbox for acceptance. Never point these at the active daily ledger or automatically replace its configuration.

The UI is served by FastAPI on the same origin at `/models`; assets are under `/console-assets`. The Vite development command proxies `/api` to a separately configured local server on port 8005. Acceptance uses the production build and the actual FastAPI application, not that development proxy. No CDN, hosted model, analytics or private-data upload is required. The current Dockerfile does not yet build/copy `web/dist`; container frontend packaging and runtime acceptance remain open.

## User flow and source boundaries

- Daily briefing reuses the existing report renderer/API and report questions. It identifies active daily-ledger data separately from the assistant's dated apparel snapshot. No data migration is performed by the UI.
- Assistant offers only server-discovered client/project names. It calls the existing `/api/supervisor/chat`; role and record checks still run inside each tool. Client/project changes start a new scoped conversation and invalidate old responses. Switching briefing/assistant/inbox tabs preserves the selected client's conversation in memory.
- Results show key measurements, retained nulls, alerts, exact source records and full report details. Numeric display rounds to two decimal places; underlying response/evidence is unchanged. Catalog counts are never labelled as stock. A pending request is shown honestly; measured tool statuses/timings appear only after completion. This is not streaming execution. Rules routing, cached reads and unmeasured tokens/cost remain explicit.
- Draft inbox supports scoped stable-cursor browsing, evidence-backed weekly draft creation, independent approve/reject, author withdrawal and revision history. Retry after a lost mutation response reuses its operation ID. Decisions use the displayed version, and conflicts require reloading. Approval never sends a message. Author editing and deeper history pagination are still pending UI features; the APIs already support them.
- Existing retail/planning/data workflows remain accessible. The migration link carries a navigation-only marker so their Home link returns to the React entry. Password cookies remain same-origin; bearer tokens deliberately do not transfer between page documents or enter browser storage. Local-token users reconnect after leaving the console. Account access links reuse `/login?sessions`.

## Verification

`scripts/check_workspace.cjs` starts an isolated seeded 12-month synthetic world on loopback port 18769, provisions random in-memory test tokens, uses actual APIs and shuts down its own fixture server. It does not alter the preserved 18-month candidate or active worker. Install/provide Playwright through `NODE_PATH`; Chrome is the default installed browser, overridable with `WORKSPACE_BROWSER`. Run from the repository root after building:

```powershell
node scripts/check_workspace.cjs
```

The final run passed 13 connected checks: briefing, real four-tool results/evidence/timing, desktop/mobile/keyboard/reduced-motion checks, stale client-response exclusion, session-expiry clearing, cursor pagination, self-approval prevention, lost-response idempotence, independent approval/history, review conflict protection, HR restrictions, conversation retention across tabs and legacy-return navigation. Fault injection delays or drops responses; it does not replace the underlying numerical results with fabricated metrics. This browser run uses bearer sessions; password/TOTP enrollment and refresh remain separate regression evidence, not newly claimed browser coverage.

Local logs: `workspace-final-browser-20261204.log` and `workspace-browser-20261203/report.json` under `.retailops/multi-agent`. Screenshots in that report directory were visually reviewed. The date in the directory records the start of this work; final acceptance completed 4 December. The mechanical design detector reported only the inherited Inter font choice; the established black/silver system was preserved.

Current gaps: Recharts dashboards, full per-client/project exploration, richer SKU/location controls, draft editing, PDF/Excel exports, cookie/TOTP browser acceptance, frontend container/CI packaging, active-candidate daily-data transition and the remaining Phase 6/8/9 work. Existing role names are shown truthfully; target-role mapping is not silently approximated. No real LLM quality or production-readiness claim is made.


Latest 4 December update: author editing/history pagination, Docker/CI configuration and real cookie-browser checks are now implemented. See the newest STATUS.md entry for 19 workspace checks, 5 password/session checks, the cookie cleanup fix, remaining runtime limitations and pending full-regression result. Earlier missing-feature statements above are historical.
