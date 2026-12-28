"""Rehearse a verified synthetic candidate migration in two disposable local PostgreSQL schemas."""

import argparse
import hashlib
import json
import os
import re
import shutil
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy import String, create_engine, insert, select
from sqlalchemy.engine import URL, Connection, make_url
from sqlalchemy.exc import ArgumentError

from app.api.schemas import RequestContext, Role
from app.data_gen.generate import canonical
from app.data_gen.models import WorldLink, WorldRecord, WorldRun, WorldSale
from app.data_gen.seed import validate
from app.db.migrate import upgrade
from app.security.policy import AccessDenied
from app.specialists.candidate import Candidate, PostgresSnapshot
from app.specialists.clients import Clients
from app.specialists.contracts import ClientQuery, InventoryQuery, ProjectQuery, WorkforceQuery
from app.specialists.employees import EmployeeAgent
from app.specialists.inventory import InventoryAgent
from app.specialists.projects import ProjectAgent

TABLES = tuple(model.__table__ for model in (WorldRun, WorldRecord, WorldLink, WorldSale))


def _target(raw: str) -> URL:
    try:
        target = make_url(raw)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid disposable PostgreSQL URL.") from None
    if (
        target.drivername != "postgresql+psycopg"
        or target.host not in {"127.0.0.1", "localhost"}
        or not re.fullmatch(r"[a-zA-Z0-9_]+_test", target.database or "")
        or target.query
        or any(os.environ.get(name) for name in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"))
    ):
        raise ValueError("Use a loopback PostgreSQL _test database without routing overrides.")
    return target.set(host="127.0.0.1")


@contextmanager
def _schema(target: URL):
    schema = "retailops_test_" + uuid4().hex
    admin = create_engine(target, hide_parameters=True)
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        try:
            scoped = target.update_query_dict({"options": f"-csearch_path={schema}"})
            engine = create_engine(scoped, hide_parameters=True)
            try:
                with engine.connect() as connection:
                    if connection.exec_driver_sql("SELECT current_schema(), current_database()").one() != (
                        schema,
                        target.database,
                    ):
                        raise ValueError("Unexpected migration target.")
                upgrade(scoped.render_as_string(hide_password=False))
                yield engine
            finally:
                engine.dispose()
        finally:
            with admin.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        admin.dispose()


def _measure(connection: Connection, destination: Connection | None = None) -> dict:
    """Count and hash every typed row, including ciphertext. Copy parents first."""
    result = {}
    for table in TABLES:
        order = [WorldRecord.client_id.is_not(None)] if table is WorldRecord.__table__ else []
        order.extend(
            column.collate("C")
            if connection.dialect.name == "postgresql" and isinstance(column.type, String)
            else column
            for column in table.primary_key
        )
        digest = hashlib.sha256()
        count = 0
        rows = connection.execute(select(table).order_by(*order).execution_options(yield_per=2000))
        for batch in rows.mappings().partitions(2000):
            values = [dict(row) for row in batch]
            count += len(values)
            for row in values:
                digest.update(canonical(row))
            if destination is not None:
                destination.execute(insert(table), values)
        result[table.name] = {"rows": count, "sha256": digest.hexdigest()}
    return result


def _backup(connection: Connection, directory: Path) -> None:
    with connection.connection.driver_connection.cursor() as cursor:
        for table in TABLES:
            with (
                (directory / table.name).open("xb") as file,
                cursor.copy(f"COPY {table.name} TO STDOUT (FORMAT BINARY)") as stream,
            ):
                for chunk in stream:
                    file.write(chunk)


def _restore(connection: Connection, directory: Path) -> None:
    with connection.connection.driver_connection.cursor() as cursor:
        for table in TABLES:
            with (
                (directory / table.name).open("rb") as file,
                cursor.copy(f"COPY {table.name} FROM STDIN (FORMAT BINARY)") as stream,
            ):
                while chunk := file.read(1024 * 1024):
                    stream.write(chunk)


def _contexts() -> tuple[RequestContext, RequestContext]:
    """Replay identical inputs, including request IDs cited as assumption evidence."""
    store = RequestContext(
        principal_id="store", role=Role.STORE_MANAGER, store_ids=["location-2"], session_id="test"
    )
    manager = RequestContext(principal_id="manager", role=Role.MANAGEMENT, session_id="test")
    return store, manager


def _specialists(
    source: Path | PostgresSnapshot, pin: str, contexts: tuple[RequestContext, RequestContext]
) -> dict:
    grants = {"store": ["client-1"], "manager": ["client-1"]}
    store, manager = contexts
    project = {"client_id": "client-1", "project_id": "project-1"}
    with (
        closing(InventoryAgent(source, pin, grants)) as inventory,
        closing(EmployeeAgent(source, pin, grants)) as employees,
        closing(ProjectAgent(source, pin, grants)) as projects,
        closing(Clients(source, pin, grants)) as clients,
    ):
        results = {}
        for run, context, query in (
            (
                inventory.run,
                store,
                InventoryQuery(client_id="client-1", sku_id="sku-001", location_id="location-2"),
            ),
            (employees.run, manager, WorkforceQuery(**project)),
            (projects.run, manager, ProjectQuery(**project)),
            (clients.run, manager, ClientQuery(client_id="client-1")),
        ):
            result = run(context, query)
            if result.status != "success" or not result.metrics:
                raise ValueError("Missing specialist evidence.")
            # SQL does not assign an order to unranked citation IDs.
            for citation in result.sources.values():
                citation.record_ids.sort()
            results[result.agent] = result.model_dump(mode="json")
            try:
                run(context, query.model_copy(update={"client_id": "client-2"}))
            except AccessDenied:
                continue
            raise ValueError("Specialist failed to enforce the client grant.")
        for selection in (
            ClientQuery(**project, mode="ticket_history", ticket_id="ticket-001"),
            ClientQuery(**project, mode="meetings"),
            ClientQuery(**project, mode="agreement_history"),
        ):
            result = clients.run(manager, selection)
            if selection.mode == "ticket_history" and not any(
                row.kind == "ticket_event" for row in result.rows
            ):
                raise ValueError("Missing ticket history.")
            results["clients"][selection.mode] = result.model_dump(mode="json")
        return results


def _verify(
    connection: Connection,
    tables: dict,
    answers: dict,
    fingerprint: str,
    contexts: tuple[RequestContext, RequestContext],
) -> None:
    connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    if _measure(connection) != tables:
        raise ValueError("Candidate counts or contents differ.")
    actual = _specialists(PostgresSnapshot(connection, fingerprint), fingerprint, contexts)
    for agent, reference in answers.items():
        if actual.get(agent) != reference:
            fields = [k for k in reference if actual.get(agent, {}).get(k) != reference[k]]
            raise ValueError(f"Scoped specialist results differ for {agent}: {fields}.")


def rehearse(database: Path, sha256: str, key: bytes, postgres_url: str) -> dict:
    target = _target(postgres_url)
    if not re.fullmatch("[a-f0-9]{64}", sha256) or not database.is_file():
        raise ValueError("A pinned SQLite candidate is required.")
    with TemporaryDirectory(prefix="retailops-portability-") as tmp:
        directory = Path(tmp)
        candidate = directory / "candidate.db"
        shutil.copyfile(database, candidate)
        with closing(Candidate(candidate, sha256, {})) as source:
            report = validate(candidate, key)
            contexts = _contexts()
            answers = _specialists(candidate, sha256, contexts)
            with _schema(target) as migrated:
                with source.engine.connect() as original, migrated.begin() as destination:
                    tables = _measure(original, destination)
                with migrated.begin() as connection:
                    _verify(connection, tables, answers, report["fingerprint"], contexts)
                    _backup(connection, directory)
        # Recover only from PostgreSQL COPY output after the first schema has gone.
        with _schema(target) as restored:
            with restored.begin() as connection:
                _restore(connection, directory)
            with restored.begin() as connection:
                _verify(connection, tables, answers, report["fingerprint"], contexts)
        return {
            "source": report["source"],
            "fingerprint": report["fingerprint"],
            "tables": tables,
            "specialists": sorted(answers),
            "restore_verified": True,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--sha256", required=True, type=str.lower)
    args = parser.parse_args()
    try:
        result = rehearse(
            args.database,
            args.sha256,
            bytes.fromhex(os.environ["RETAILOPS_WORLD_KEY"]),
            os.environ["RETAILOPS_TEST_POSTGRES_URL"],
        )
    except Exception:
        parser.exit(1, "Candidate portability check failed. Check the disposable target, snapshot and key.\n")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
