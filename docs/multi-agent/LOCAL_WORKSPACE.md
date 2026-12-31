# Run RetailOps with local Qwen

The local demo serves the React workspace, daily briefing, assistant, draft inbox, retail, employee, management and source records pages on one loopback origin. It uses synthetic data and creates its own accounts. Keep it on this computer. It uses HTTP for development.

## First setup on Windows

Use the repository root with Python 3.11, Node.js with npm, and Ollama installed. Use an existing virtual environment if you already have one. The model download is needed once per Ollama model directory.

~~~powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-auth.txt -r requirements-platform.txt
npm.cmd ci
npm.cmd run build:workspace
ollama pull qwen2.5:7b
ollama list
~~~

Add these settings to the local, ignored `.env` file. Update any existing entries in place.

~~~dotenv
RETAILOPS_SUPERVISOR_PROVIDER=ollama
RETAILOPS_OLLAMA_URL=http://127.0.0.1:11434
RETAILOPS_OLLAMA_MODEL=qwen2.5:7b
RETAILOPS_LLM_TIMEOUT_SECONDS=90
~~~

Run `.venv\Scripts\python.exe -m app.local_workspace init` **once**. Initialization refuses to replace an existing workspace. It creates an 18-month snapshot, a local sample document index, seven days of simulated store activity, empty planning and draft stores, and new login credentials. No assessment database is imported or modified.

## Start or reopen

Start Ollama and run the following command from the repository root.

~~~powershell
.venv\Scripts\python.exe -m app.local_workspace serve
~~~

Open [RetailOps](http://127.0.0.1:8005/models). Use the exact host shown for the login origin. If the port is occupied, pass `--port 8006` to `serve` and use the corresponding URL. Stop the foreground server with Ctrl+C. Rebuild after React changes and restart after Python or configuration changes.

Find the generated passwords in `secrets/local-workspace/accounts.txt`. On first sign-in, set up an authenticator and save recovery codes privately. Keep that directory and `.retailops/local-workspace` together for local backups. Never publish these files.

| Demo account | What to try |
| --- | --- |
| `admin@example.test` | Open the assistant and use all four readers. Create an unsent draft. |
| `reviewer@example.test` | Review a saved draft from a different account in another browser profile. Approval keeps it unsent. |
| `hr@example.test` | Check HR access scoped to client 1. |

## Review the simulation

On the linked Retail operations screen, the completed date comes from the local apparel ledger. This workspace projects completed trading days during initialization and catch-up. No intraday worker runs against this ledger. A new demo has seven days of sales. Replenishment waits for 14 consecutive completed days. Until then, use the stock check, historical sales, source records and the previous-day briefing. Individual shifts require HR access. Current attendance can be unknown when today's shifts have not been recorded.

See the [verified interface walkthrough](UI_REVAMP.md) for the separate short-history and extended-history checks.

## Check the supervisor

In **Assistant**, choose the first client and project. Ask “How many units are in stock?” or “Give me an overall executive status update.” Under **How this answer was made**, look for **Local model routing**, `qwen2.5:7b` and token counts. Qwen classifies the question. The authorized specialists compute facts and citations. The model cannot change permissions or write records.

“Which SKUs would run short if demand rises 20%?” and “Draft a weekly report” use explicit rules. Follow up on the report with “Why is it amber?” The weekly text is a preview. Use **Draft inbox** to save a version for review.

**Local rules fallback** means the local model request failed or returned invalid output. Check `ollama list` and try `ollama run qwen2.5:7b "Reply with OK"`. A cold load can take several seconds. Leave enough memory for Ollama and retry the question in a new conversation. No hosted model is contacted.

With **Whole client** selected, ask “What is our sprint velocity?” to see each project's average completed points per recorded sprint. Each result has its own citations. Teams may estimate points differently, so there is no combined average. Select a project to see its velocity alongside its delivery metrics.

With the first client selected, keep the dropdown at **Whole client** and try “What about project-1?”, “Why is it red?”, “How many hours are we short?”, “Which tasks are blocked?” and “Same for all projects?” in sequence after the velocity question. [Project conversations](SUPERVISOR.md#project-conversations) describes the evidence behind each turn.

## Data and time

The briefing and assistant share the same completed sales days, ending yesterday in Asia/Kolkata. The ledger uses each SKU’s home store. Inventory portfolios may include other authorized locations, including warehouse stock. Compare sales and balances at the same SKU, store and date. Refreshes preserve original ticket and leave dates while the reporting date advances.

To generate missing days, stop the local server, back up the data and private folders separately, run `.venv\Scripts\python.exe -m app.local_workspace catch-up`, then serve after success. The command checks coverage, stages the ledger, specialist snapshot and document index, and switches the private active pointer after verification. The original stores, accounts, approvals and previous generations are retained. If publication fails, resolve the reported issue and retry before serving. No scheduled worker is started.

## Optional verification

Run `.venv\Scripts\python.exe -m tests.platform.evaluate_local_routing` to measure the installed classifier on 36 synthetic development questions. It compares the exact set of readers and Client Relations mode, and reports token usage and latency. This check bypasses supervisor rules and never opens a database. Use the browser check for end-to-end behavior.

The end-to-end check uses Chrome, Playwright and the configured local model. It creates and removes a separate temporary workspace, tests sign-in and authenticator enrollment, checks model routing and citations, then saves and approves a disposable draft. It uses no personal login, never sends a message and fails on unexpected routing fallback.

~~~powershell
npm.cmd install --prefix .retailops/browser-tests --no-save --no-audit --no-fund playwright
$env:NODE_PATH = (Resolve-Path -LiteralPath '.retailops\browser-tests\node_modules').Path
.venv\Scripts\python.exe -m tests.platform.check_local_workspace
~~~
