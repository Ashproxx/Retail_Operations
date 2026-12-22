"""Disposable schema per live PostgreSQL test. No application database fallback."""

import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url


def postgres_test_target(raw: str) -> URL:
    target = make_url(raw)
    # Forbid query parameters (including host, hostaddr, service and options)
    # that could override the validated connection target or search path.
    if (
        target.drivername != "postgresql+psycopg"
        or target.host not in {"127.0.0.1", "localhost"}
        or not target.database
        or not target.database.endswith("_test")
        or target.query
    ):
        raise ValueError("Use a local postgresql+psycopg database ending in _test without URL options.")
    return target


@pytest.fixture
def postgres_url() -> Iterator[str]:
    raw = os.environ.get("RETAILOPS_TEST_POSTGRES_URL")
    if not raw:
        if os.environ.get("RETAILOPS_REQUIRE_POSTGRES_TESTS") == "1":
            pytest.fail("Live PostgreSQL checks require RETAILOPS_TEST_POSTGRES_URL.")
        pytest.skip("No disposable local PostgreSQL test service configured")
    target = postgres_test_target(raw)
    # libpq can route a valid loopback URL elsewhere using inherited settings.
    # Reject these overrides before creating an engine or opening a connection.
    if os.environ.get("PGHOSTADDR") or os.environ.get("PGSERVICE"):
        pytest.fail("Unset PGHOSTADDR and PGSERVICE before running PostgreSQL tests.")
    schema = "retailops_test_" + uuid4().hex
    engine = create_engine(target, hide_parameters=True)
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        try:
            scoped = target.update_query_dict({"options": f"-csearch_path={schema}"})
            yield scoped.render_as_string(hide_password=False)
        finally:
            with engine.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    finally:
        engine.dispose()
