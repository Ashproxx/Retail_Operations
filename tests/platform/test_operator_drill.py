"""Operator recovery through the private CLI and the owner's HTTPS sign-in flow."""

import os
import secrets
import subprocess
import sys

import pyotp
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.auth import __main__ as cli
from app.auth.http import ACCESS
from app.db.migrate import upgrade
from app.integration.config import RuntimeSettings
from app.main import create_app
from tests.platform.test_credentials import EMAIL, PASSWORD, provision

ORIGIN = "https://testserver"
COMMAND = [sys.executable, "-m", "app.auth", "--action", "reenroll"]


def _terminal(env, answer):
    import pty
    import select

    master, slave = pty.openpty()
    transcript = bytearray()
    try:
        # A new session prevents getpass from opening the developer's controlling tty.
        with subprocess.Popen(
            COMMAND, env=env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True
        ) as process:
            try:
                for prompt, reply in [(b"(hidden): ", EMAIL), (b"owner: ", answer)]:
                    while prompt not in transcript:
                        if not select.select([master], [], [], 15)[0]:
                            pytest.fail("Operator prompt timed out", pytrace=False)
                        transcript.extend(os.read(master, 4096))
                    os.write(master, (reply + "\n").encode())
                status = process.wait(timeout=15)
                while select.select([master], [], [], 0)[0]:
                    transcript.extend(os.read(master, 4096))
            finally:
                if process.poll() is None:
                    process.kill()
    finally:
        os.close(slave)
        os.close(master)
    return status, transcript.decode()


def _operator(env, answer, monkeypatch, capsys):
    if sys.platform == "win32":  # No stdlib pty. Exercise the same CLI with just its prompts patched.
        with monkeypatch.context() as patch:
            for key, value in env.items():
                patch.setenv(key, value)
            patch.setattr(sys, "argv", COMMAND[2:])
            patch.setattr(sys.stdin, "isatty", lambda: True)
            patch.setattr(sys.stdout, "isatty", lambda: True)
            patch.setattr(cli.getpass, "getpass", lambda prompt: EMAIL)
            patch.setattr("builtins.input", lambda prompt: answer)
            status = 0
            try:
                cli.main()
            except SystemExit as exc:
                status = exc.code
            captured = capsys.readouterr()
            output = captured.out + captured.err
    else:
        status, output = _terminal(env, answer)
    if EMAIL in output:
        pytest.fail("Private prompt echoed the account address", pytrace=False)
    if answer != "VERIFIED":
        assert status == 2
        return None
    assert status == 0
    return SecretStr(output.splitlines()[-1])


def _post(client, action, expected=200, **data):
    response = client.post(f"/api/password/{action}", json=data)
    assert response.status_code == expected
    return response.json()


def _enroll(client, password):
    proof = _post(client, "begin", email=EMAIL, password=password)
    assert proof["purpose"] == "enroll"
    challenge = proof["challenge"]
    setup = _post(client, "setup", challenge=challenge)
    assert client.get("/api/auth/session").status_code == 401
    result = _post(client, "enroll", challenge=challenge, code=pyotp.TOTP(setup["setup_key"]).now())
    count = len(result["recovery_codes"])
    assert count == 10
    assert client.get("/api/auth/session").status_code == 200
    return client.app.state.password_auth.sessions.authenticate(client.cookies[ACCESS], "drill")


def test_operator_recovery_round_trip(tmp_path, monkeypatch, capsys):
    for name in list(os.environ):
        if name.startswith("RETAILOPS_"):
            monkeypatch.delenv(name)
    url = "sqlite+pysqlite:///" + (tmp_path / "auth.db").as_posix()
    upgrade(url)
    env = {"RETAILOPS_AUTH_DATABASE_URL": url, "RETAILOPS_AUTH_KEY": secrets.token_hex(32)}
    settings = RuntimeSettings(
        _env_file=None,
        password_login=True,
        auth_origin=ORIGIN,
        auth_database_url=SecretStr(url),
        auth_key=SecretStr(env["RETAILOPS_AUTH_KEY"]),
        database_url=SecretStr("sqlite+pysqlite:///:memory:"),
        state_dir=tmp_path / "state",
        llm_provider="deterministic",
    )
    headers = {"Origin": ORIGIN, "X-RetailOps-Request": "1"}
    with TestClient(create_app(settings), base_url=ORIGIN, headers=headers) as client:
        credentials = client.app.state.password_auth.credentials
        provision(credentials)
        before = _enroll(client, PASSWORD)
        anchor = credentials.verify_audit()
        _operator(env, "cancel", monkeypatch, capsys)
        credentials.verify_audit(anchor)
        assert client.get("/api/auth/session").status_code == 200

        invitation = _operator(env, "VERIFIED", monkeypatch, capsys)
        assert client.get("/api/auth/session").status_code == 401
        _post(client, "begin", expected=401, email=EMAIL, password=PASSWORD)
        replacement = "new synthetic operator drill password"
        _post(client, "accept-invite", challenge=invitation.get_secret_value(), password=replacement)
        assert client.get("/api/auth/session").status_code == 401
        after = _enroll(client, replacement)
        same_owner = after.principal_id == before.principal_id
        assert same_owner and after.role == before.role and after.store_ids == before.store_ids
        credentials.verify_audit()
