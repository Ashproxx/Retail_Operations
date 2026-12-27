"""Independent worker engines exercise the rolling password limits on temporary stores."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text

from app.auth.http import PasswordAuth
from app.db.migrate import check, upgrade
from app.integration.config import RuntimeSettings
from app.main import create_app
from tests.platform.test_credentials import KEY


@pytest.fixture
def settings(tmp_path):
    url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(url)
    return RuntimeSettings(
        _env_file=None,
        password_login=True,
        auth_origin="https://testserver",
        auth_database_url=SecretStr(url),
        auth_key=SecretStr(KEY.hex()),
        database_url=SecretStr("sqlite+pysqlite:///" + (tmp_path / "data.db").as_posix()),
        auth_rate_limit_url=SecretStr("sqlite+pysqlite:///" + (tmp_path / "limits.db").as_posix()),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
    )


def exercise_workers(settings):
    address = "192.0.2.251"
    with closing(PasswordAuth(settings)) as one, closing(PasswordAuth(settings)) as two:
        workers = (one, two)
        with ThreadPoolExecutor(max_workers=8) as pool:
            assert sum(pool.map(lambda i: workers[i % 2].limit(address), range(50))) == 30
            assert sum(pool.map(lambda i: workers[i % 2].limit(f"192.0.2.{i}"), range(110))) == 90
        assert not one.limit("198.51.100.1")
        with two.shared_limits.engine.begin() as connection:
            rows = connection.scalars(text("SELECT address_digest FROM password_attempts")).all()
            assert len(rows) == 120
            assert rows.count(one.credentials.secrets.digest("rate-limit-address", address)) == 30
            assert all(len(row) == 64 and "." not in row for row in rows)
            connection.execute(text("UPDATE password_attempts SET accepted_at = accepted_at - 61"))
        assert one.limit(address)
        with two.shared_limits.engine.connect() as connection:
            assert connection.scalar(text("SELECT COUNT(*) FROM password_attempts")) == 1


def test_workers_sqlite(settings, tmp_path):
    exercise_workers(settings)
    assert b"192.0.2.251" not in (tmp_path / "limits.db").read_bytes()
    check(settings.auth_database_url.get_secret_value())


def test_workers_postgres(settings, postgres_url):
    settings.auth_rate_limit_url = SecretStr(postgres_url)
    exercise_workers(settings)


def test_local_default_is_per_process(settings, tmp_path, monkeypatch):
    monkeypatch.delenv("RETAILOPS_AUTH_RATE_LIMIT_URL", raising=False)
    settings.auth_rate_limit_url = RuntimeSettings(_env_file=None).auth_rate_limit_url
    with closing(PasswordAuth(settings)) as one, closing(PasswordAuth(settings)) as two:
        assert one.shared_limits is None
        assert all(one.limit("192.0.2.1") for _ in range(30))
        assert not one.limit("192.0.2.1")
        assert two.limit("192.0.2.1")
    assert not (tmp_path / "limits.db").exists()


def test_misconfigured_store_refused(settings, tmp_path):
    for target in (
        settings.auth_database_url,
        settings.database_url,
        SecretStr("sqlite+pysqlite:///:memory:"),
        SecretStr("sqlite+pysqlite:///" + (tmp_path / "missing" / "limits.db").as_posix()),
    ):
        settings.auth_rate_limit_url = target
        with pytest.raises(ValueError, match="dedicated"):
            PasswordAuth(settings)
    check(settings.auth_database_url.get_secret_value())


def test_http_store_failure_and_forwarding_headers(settings):
    with TestClient(create_app(settings), base_url=settings.auth_origin) as client:
        auth = client.app.state.password_auth
        headers = {"Origin": settings.auth_origin, "X-RetailOps-Request": "1"}
        for i in range(31):
            headers["X-Forwarded-For"] = f"192.0.2.{i}"
            response = client.post("/api/password/begin", headers=headers, json={})
            assert response.status_code == (422 if i < 30 else 429)
        assert response.headers["Retry-After"] == "60"
        with auth.shared_limits.engine.begin() as connection:
            connection.execute(text("DROP TABLE password_attempts"))
        response = client.post("/api/password/refresh", headers=headers, json={})
        assert response.status_code == 503
        assert "password_attempts" not in response.text
        assert not auth.global_attempts
