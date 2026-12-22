# Explicit migrations and PostgreSQL development foundation

The opt-in stack runs the API with a migrated PostgreSQL database and packaged React assets. It starts without grants, demo users or a candidate dataset. The password/TOTP and synthetic world tables are present, but authentication and the consulting workspace require separate provisioning. The candidate seeder, planning, daily ledger, model registry and shopper companion stores still use their own storage contracts. This stack leaves the existing website and worker untouched.

## Install and verify

From the repository root, with the existing virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m ruff check
.\.venv\Scripts\python.exe -m ruff format --check
.\.venv\Scripts\python.exe -m pytest tests/platform tests/foundation -q
```

`requirements-dev.txt` includes the application, migration, credential and quality requirements. The full analytics suite also uses `requirements-auxiliary.txt` on Python 3.12. Ruff covers `app/db`, `app/auth`, `app/data_gen`, `app/specialists`, `app/llm`, `migrations` and `tests/platform`. Run `python -m pre_commit install` only if you want local hooks. The Makefile exposes equivalent `platform-*` targets for environments with Make.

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
docker compose -f compose.multi-agent.yml up --build --wait --wait-timeout 180
docker compose -f compose.multi-agent.yml ps
docker compose -f compose.multi-agent.yml exec -T api python -m app.db check
docker compose -f compose.multi-agent.yml exec -T api python -m scripts.check_workspace_assets --base-url http://127.0.0.1:8000
```

Open `http://127.0.0.1:8005/health`. The API should return HTTP 200 there and HTTP 401 at `/api/retail/options` without a grant. PostgreSQL readiness requires a successful authenticated query before migration. The PostgreSQL service has no published host port. The API uses the deterministic provider and mounts only isolated named volumes. No hosted model, telemetry service, original data folder or current planning store is configured.

Retain the development password privately for this volume's lifetime. A regenerated password does not change the PostgreSQL role password inside an existing volume. The environment variable must remain available for subsequent Compose commands; Docker administrators can inspect container environments, so this is not production secret management. Prefer a secret manager/container secrets in a separately approved production setup. Never share unredacted `docker compose config` or `docker inspect` output.

Stop without deleting data:

```powershell
docker compose -f compose.multi-agent.yml down
```

Do not add `--volumes` as routine cleanup. The project name `retailops-multiagent-dev`, its volumes and port are distinct from the existing local assessment website and worker.

## Tests and CI

SQLite checks run by default. For live checks use a disposable PostgreSQL database on `localhost` or `127.0.0.1` with a name ending in `_test` and permission to create schemas. Supply `RETAILOPS_TEST_POSTGRES_URL` privately using the `postgresql+psycopg` driver. The fixture rejects URL query options and creates a unique `retailops_test_*` schema for each test. It drops only the schema it created. No application URL is used as a fallback.

With that URL supplied, run the same required PostgreSQL checks as CI in a fresh shell.

```powershell
$env:RETAILOPS_REQUIRE_POSTGRES_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest tests/platform/test_migrations.py tests/platform/test_credentials.py tests/foundation -q
```

The required mode fails if the URL is missing. Without it, three live tests skip when no URL is supplied. They cover scoped reads and rollback, application restart and refusal of a damaged synthetic sales schema, and concurrent MFA plus immutable audit records.

Pushes to `omer` and pull requests trigger both workflows. The foundation matrix uses PostgreSQL 16 with Python 3.11 and 3.12. Its Compose job checks migration sequencing, health, static assets, unauthenticated denial and schema validity after restart. The image installs runtime, platform and authentication dependencies, checks dependency consistency and imports the API as the unprivileged service user. The workspace job builds from the Node 24 lockfile and exercises JavaScript tests and browser journeys.

Local verification on Windows with Python 3.11 and a disposable PostgreSQL 16.16 cluster passed 63 foundation, migration and credential tests, including restart and schema drift detection. The isolated workspace passed 16 JavaScript tests, its production build, packaged asset validation and Ruff. Docker was unavailable locally. Check the container job for Compose acceptance on the target commit.

## Recovery and future migrations

Current head is `20261201_0004`. The original 15 core tables in `0001` are followed by credential tables and audit triggers in `0002`, sessions in `0003`, and synthetic runs, records, links and balanced sales in `0004`. See [credential storage and key recovery](CREDENTIALS.md). Existing managed sandbox databases need an explicit upgrade before the current migrated-mode application can start. This does not alter the legacy assessment launchers.

1. Use a fresh database for this baseline. It refuses unmanaged pre-existing tables, preserving the original file rather than adopting it implicitly.
2. Before future schema changes, stop relevant writers and make an engine-appropriate consistent backup (`pg_dump` for PostgreSQL; SQLite backup API for SQLite). Record the application revision alongside it and verify restoration into a different database before replacing any target.
3. Run the explicit upgrade once as a maintenance task. Compose models this as a one-shot service. Migration concurrency is not supported; do not start multiple migration jobs against the same database.
4. On failure, keep the failed database for diagnosis and restore into a separate target. SQLite DDL can leave partial tables on interruption; the guard will refuse automatic adoption. Do not delete partial tables or `stamp head` to force acceptance.
5. Point a matching application version at the restored target and run `check` plus scoped read/rollback acceptance. Only then consider an operator-controlled switch. This phase does not perform that switch on the active assessment data.

Baseline downgrade is intentionally disabled to prevent dropping all core tables. Future migrations must retain frozen operations, explicit upgrade behavior, rollback/recovery notes and both dialect tests. Rewriting the initial revision to match later models is not a migration.

Implementation references: [Alembic migration environments](https://alembic.sqlalchemy.org/en/latest/tutorial.html), [SQLAlchemy psycopg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg), and [Compose dependency readiness](https://docs.docker.com/compose/how-tos/startup-order/).
