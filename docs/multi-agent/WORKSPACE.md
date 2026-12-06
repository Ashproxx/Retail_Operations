# Unified workspace integration

The first React/Vite/Tailwind migration connects the existing daily briefing, supervisor and persistent draft inbox. It uses the same FastAPI process and authentication. `/models` and the HTML root serve this shell only when `candidate_database` explicitly configures the supervisor. Without that setting, existing entry points retain their legacy behavior. This is a partial Phase 7 checkpoint, not a finished PDF or production release.

## Build and run locally

From the repository root, use Node 24 and the pinned lockfile:

```powershell
npm.cmd ci
npm.cmd run build:workspace
```

The generated `web/dist` directory is ignored. Build it before starting a candidate-enabled server; otherwise its entry page returns an explicit 503 build instruction. The existing Python launch/runtime configuration is unchanged. First follow [candidate configuration](SYNTHETIC_WORLD.md), [supervisor settings](SUPERVISOR.md), [draft inbox initialization](CLIENT_RELATIONS.md) and [password sessions](SESSIONS.md). Reuse a running process where appropriate; inspect ports/processes before starting one. Keep a separate runtime database, audit directory and inbox for acceptance. Never point these at the active daily ledger or automatically replace its configuration.

The UI is served by FastAPI on the same origin at `/models`; assets are under `/console-assets`. The Vite development command proxies `/api` to a separately configured local server on port 8005. Acceptance uses the production build and the actual FastAPI application, not that development proxy. No CDN, hosted model, analytics or private-data upload is required. The Dockerfile builds the workspace in a Node 24 stage and copies the generated assets into the Python image. Host `web/dist` is excluded from the image context. The Multi-agent foundation CI run 47319692222 verified packaged assets over HTTP, PostgreSQL/Compose startup and restart on 4 December; Docker remains unavailable locally. The separate legacy-workflow repair is still local and awaits a permitted push/rerun.

## User flow and source boundaries

- Daily briefing reuses the existing report renderer/API and report questions. It identifies active daily-ledger data separately from the assistant's dated apparel snapshot. No data migration is performed by the UI.
- Assistant offers only server-discovered client/project names. It calls the existing `/api/supervisor/chat`; role and record checks still run inside each tool. Client/project changes start a new scoped conversation and invalidate old responses. Switching briefing/assistant/inbox tabs preserves the selected client's conversation in memory.
- Inventory readers can select an authorized catalog SKU and location inside the Assistant. Selecting a SKU requires an explicit location; leaving the SKU blank retains portfolio analysis. SKU choices are filtered by client and tool permission, and locations by server-owned scope. Changing SKU/location starts a new conversation and excludes old responses. Catalog metadata is never presented as stock; item answers reuse the existing Inventory specialist and its cited stock record. Discovery audits the IDs actually returned.
- Results show key measurements, retained nulls, alerts, exact source records and full report details. Numeric display rounds to two decimal places; underlying response/evidence is unchanged. Catalog counts are never labelled as stock. A pending request is shown honestly; measured tool statuses/timings appear only after completion. This is not streaming execution. Rules routing, cached reads and unmeasured tokens/cost remain explicit.
- Draft inbox supports scoped stable-cursor browsing, evidence-backed weekly draft creation, independent approve/reject, author withdrawal and revision history. Retry after a lost mutation response reuses its operation ID. Decisions use the displayed version, and conflicts require reloading. Approval never sends a message. Authors can edit unsent drafts with expected-version checks and stable retry receipts. History pages ten revisions at a time, frozen at the displayed version; newer revisions require reload before decisions. Acceptance includes 105 revisions and delayed edit/review/history responses.
- Existing retail/planning/data workflows remain accessible. The migration link carries a navigation-only marker so their Home link returns to the React entry. Password cookies remain same-origin; bearer tokens deliberately do not transfer between page documents or enter browser storage. Local-token users reconnect after leaving the console. Account access links reuse `/login?sessions`.

## Verification

`scripts/check_workspace.cjs` starts an isolated seeded 12-month synthetic world on loopback port 18769, provisions random in-memory test tokens, uses actual APIs and shuts down its own fixture server. It does not alter the preserved 18-month candidate or active worker. Install/provide Playwright through `NODE_PATH`; Chrome is the default installed browser, overridable with `WORKSPACE_BROWSER`. Run from the repository root after building:

```powershell
node scripts/check_workspace.cjs
```

The 5 December run passed **23 connected browser checks** on real local APIs: briefing, four-tool results/evidence/timing, desktop/mobile/keyboard/reduced motion, client and inventory-selection response races, session expiry, pagination, idempotent retries, independent approval, 105-version history, editing/review conflicts, HR restrictions, conversation retention and legacy-return navigation. SKU selection verifies actual stock-record citations and rejects incomplete item scope. Accounts without inventory permission receive neither SKU metadata nor those controls. Fault injection delays or drops responses; it does not fabricate numerical results.

Separate **5 password/session browser checks passed on 4 December**, after the logout/cookie fix: enrollment/TOTP, CSRF writes, refresh rotation, current-session revocation, recovery login/logout/replay. Run `node scripts/check_workspace_sessions.cjs` with the same environment to reproduce. This is explicit loopback development acceptance; production HTTPS/distributed acceptance remains open.

Logs and screenshots are local under `.retailops/multi-agent`: `workspace-inventory-browser-20261205.log`, `workspace-inventory-browser-20261205/report.json` and the inventory-scope screenshots; the previous cookie log is `workspace-cookie-final-20261204.log`. The new production build passed, and the mobile and desktop inventory screenshots were visually inspected. `RETAILOPS_PYTHON` selects the fixture interpreter; `WORKSPACE_OUTPUT_DIR` selects a local evidence directory. CI sets `WORKSPACE_BROWSER=chromium`; installed Chrome is the local default. All browser worlds are disposable synthetic fixtures and leave the active worker/data untouched.

Current gaps: Recharts dashboards, fuller per-client/project exploration, PDF/Excel exports, active-candidate daily-data transition and remaining Phase 6/8/9 work. Existing role names remain explicit; the target Admin/HR/Manager/Viewer mapping is still pending. Real-model quality is unmeasured. No full-PDF or production-readiness claim is made. See STATUS.md for full regression sequencing and the unpushed CI fix.
