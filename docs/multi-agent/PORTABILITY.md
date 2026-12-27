# Phase 3 candidate portability

This opt-in rehearsal verifies a sealed synthetic SQLite candidate against two new PostgreSQL schemas. It does not switch the application, change active data or touch worker schedules.

Install the project development dependencies. Use a disposable local PostgreSQL database ending in `_test` with schema creation rights. Privately set `RETAILOPS_TEST_POSTGRES_URL` to a `postgresql+psycopg` URL on localhost or 127.0.0.1 without query parameters. Unset PGHOSTADDR, PGSERVICE and PGOPTIONS. Supply the original 32-byte `RETAILOPS_WORLD_KEY` in hex. The application database URL is ignored.

Use a closed, standalone candidate from the [seeder](SYNTHETIC_WORLD.md). Pass its previously verified file SHA-256, distinct from its logical fingerprint.

```powershell
python -m app.data_gen.portability --database .retailops/multi-agent/apparel-candidate.db --sha256 $verifiedFileHash
```

The command checks the file pin and validates a private temporary copy. Alembic initializes a unique schema. Only world_runs, world_records, world_links and world_sales are transferred. Each table is counted and hashed in deterministic key order, including encrypted employee fields.

Inventory for SKU 001 at location 2, project 1 capacity and delivery, and client 1 ticket results must agree across SQLite, migrated PostgreSQL and restored PostgreSQL. Each specialist must deny client 2. PostgreSQL reads share one read-only repeatable-read transaction per comparison. Citation IDs are sorted before comparison.

The check takes a temporary binary PostgreSQL COPY backup of those four tables, removes the first schema and restores into a second freshly migrated schema on the same server. Both schemas and the temporary files are cleaned up on normal exit or handled failure. If interrupted, inspect the disposable server for abandoned retailops_test_ schemas before retrying. No durable backup is retained. This verifies candidate data recovery only. It excludes application accounts, grants, the daily ledger, server configuration and cross-version recovery.

Run the integration checks with the same disposable URL and `RETAILOPS_REQUIRE_POSTGRES_TESTS=1`. Tests generate their own synthetic candidate and key.

```powershell
python -m pytest -q tests/platform/test_portability.py
```
