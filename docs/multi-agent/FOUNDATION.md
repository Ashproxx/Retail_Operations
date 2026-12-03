# Explicit migrations and PostgreSQL development foundation

This opt-in foundation runs the existing application. It does not initialize the new consulting demo, implement password/TOTP authentication, or port the planning, seasonal ledger, model registry and shopper companion stores to PostgreSQL. Continue using the existing website launcher and active assessment database for the current demonstration.

## Install and verify

From the repository root, with the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-quality.txt -r requirements-auth.txt
.\.venv\Scripts\python.exe -m ruff check
.\.venv\Scripts\python.exe -m ruff format --check
.\.venv\Scripts\python.exe -m pytest tests/platform tests/foundation -q
```

On a fresh environment install `requirements-dev.txt`, which includes the application, migration, credential and quality requirements. Ruff currently covers only `app/db`, `app/auth`, `migrations` and `tests/platform`; this is not a whole-repository lint pass. Optional `python -m pre_commit install` installs the configured local hooks; no hook is installed automatically. The Makefile exposes equivalent `platform-*` targets for environments with Make. Windows does not require Make.

## Isolated SQLite acceptance

Use a fresh PowerShell session and a new scratch database; do not point this at the active assessment or planning files:

```powershell
New-Item -ItemType Directory -Force .retailops/multi-agent | Out-Null
$env:RETAILOPS_DATABASE_URL = 'sqlite+pysqlite:///.retailops/multi-agent/sandbox.db'
.\.venv\Scripts\python.exe -m app.db upgrade
.\.venv\Scripts\python.exe -m app.db check
Remove-Item Env:RETAILOPS_DATABASE_URL
```

The migration CLI requires an explicit environment URL and never reads `.env` to choose a target. It accepts `sqlite+pysqlite` and `postgresql+psycopg`; transient in-memory migration targets are refused. Failed operations suppress connection/error details. `sql` prints offline SQL for review without connecting. Keep URLs/passwords out of shell history, shared logs and reports.

`RETAILOPS_SCHEMA_MODE=migrated` makes application startup require the current revision and matching SQLAlchemy metadata. It does not migrate automatically. A database with unknown/missing revisions, missing or altered columns/indexes/constraints, or extra application tables is rejected. A fresh-process `check` repeats this comparison; it does not validate all business data or establish corruption-free backups. Runtime checks are cached after successful startup, so use separate checks after operator maintenance.

Default `legacy` mode preserves existing launchers and their table setup. Never set the assessment launcher to migrated mode: its immutable ledger and domain-specific companion schemas have their own migration contracts. Do not use Alembic `stamp` to bypass this distinction.

## Isolated PostgreSQL Compose

Prerequisites: Docker Engine and the Compose plugin, an available loopback port 8005, and enough local disk for the existing ML/RAG dependencies. Inspect running services before starting. The following generates a development-only password in memory, not in Git or console output:

```powershell
$env:RETAILOPS_DEV_DB_PASSWORD = (& .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))").Trim()
docker compose -f compose.multi-agent.yml config --quiet
docker compose -f compose.multi-agent.yml up --build -d
docker compose -f compose.multi-agent.yml ps
docker compose -f compose.multi-agent.yml exec -T api python -m app.db check
```

Open `http://127.0.0.1:8005/health`. Phase 1 creates empty tables and denies protected API requests without a grant. It does not offer the Phase 2 password/TOTP journey or seed fake users. The PostgreSQL service has no published host port. The API uses the deterministic provider and mounts only isolated named volumes. No remote LLM, telemetry service, original data folder, credentials or current planning store is configured.

Retain the development password privately for this volume's lifetime. A regenerated password does not change the PostgreSQL role password inside an existing volume. The environment variable must remain available for subsequent Compose commands; Docker administrators can inspect container environments, so this is not production secret management. Prefer a secret manager/container secrets in a separately approved production setup. Never share unredacted `docker compose config` or `docker inspect` output.

Stop without deleting data:

```powershell
docker compose -f compose.multi-agent.yml down
```

Do not add `--volumes` as routine cleanup. The project name `retailops-multiagent-dev`, its volumes and port are distinct from the existing local assessment website and worker.

## Tests and CI

`tests/platform/test_migrations.py` runs SQLite acceptance by default and skips live PostgreSQL unless `RETAILOPS_TEST_POSTGRES_URL` is explicitly set. The live test accepts only localhost/127.0.0.1 and a database name ending `_test`; it creates a unique `retailops_test_*` schema and removes that schema afterward. Use a disposable local test database, never client data. CI provisions PostgreSQL and runs both Python 3.11 and 3.12; a separate container job checks migration sequencing, health, unauthenticated denial and restart.

Local results on 1 December 2026: 35 passed / one live-PostgreSQL skip on both Python 3.12.10 and isolated Python 3.11.9. The full existing-environment regression passed 447 tests with two skips. The 3.11 run covers the focused foundation only, not all ML/RAG dependencies or model evaluation. No remote CI result is claimed until the owner commits/pushes and a run succeeds. Docker/actual PostgreSQL acceptance remains unverified on the current Windows host. Offline SQL is a syntax-generation check only.

## Recovery and future migrations

Current head is `20261201_0002`: five additional credential tables and append-only audit triggers, with no seeded users. The baseline `20261201_0001` still contains exactly the original 15 core tables. See [credential storage and key recovery](CREDENTIALS.md). Existing managed sandbox databases need an explicit upgrade before the current migrated-mode application can start. This does not alter the legacy assessment launchers.

1. Use a fresh database for this baseline. It refuses unmanaged pre-existing tables, preserving the original file rather than adopting it implicitly.
2. Before future schema changes, stop relevant writers and make an engine-appropriate consistent backup (`pg_dump` for PostgreSQL; SQLite backup API for SQLite). Record the application revision alongside it and verify restoration into a different database before replacing any target.
3. Run the explicit upgrade once as a maintenance task. Compose models this as a one-shot service. Migration concurrency is not supported; do not start multiple migration jobs against the same database.
4. On failure, keep the failed database for diagnosis and restore into a separate target. SQLite DDL can leave partial tables on interruption; the guard will refuse automatic adoption. Do not delete partial tables or `stamp head` to force acceptance.
5. Point a matching application version at the restored target and run `check` plus scoped read/rollback acceptance. Only then consider an operator-controlled switch. This phase does not perform that switch on the active assessment data.

Baseline downgrade is intentionally disabled to prevent dropping all core tables. Future migrations must retain frozen operations, explicit upgrade behavior, rollback/recovery notes and both dialect tests. Rewriting the initial revision to match later models is not a migration.

Implementation references: [Alembic migration environments](https://alembic.sqlalchemy.org/en/latest/tutorial.html), [SQLAlchemy psycopg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg), and [Compose dependency readiness](https://docs.docker.com/compose/how-tos/startup-order/).
