"""Disposable synthetic browser acceptance server, never an active dataset launcher."""

import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi import HTTPException, Request
from pydantic import SecretStr

from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.specialists.inbox import initialize

if __name__ == "__main__":
    with TemporaryDirectory(prefix="retailops-workspace-") as directory:
        root = Path(directory)
        seed(root / "world.db", Config(date(2026, 12, 1), 2026, 12), b"t" * 32)
        initialize(root / "inbox.db")
        tokens = json.loads(os.environ["WORKSPACE_TEST_TOKENS"])
        roles = {"author": "MANAGEMENT", "reviewer": "ADMIN", "hr": "HR_ADMIN"}
        grants = [
            {
                "token_sha256": hashlib.sha256(value.encode()).hexdigest(),
                "principal_id": name,
                "role": roles[name],
                "store_ids": ["location-2"],
            }
            for name, value in tokens.items()
        ]
        (root / "grants.json").write_text(json.dumps(grants))
        password = os.environ.get("WORKSPACE_TEST_PASSWORD")
        port = int(os.environ.get("WORKSPACE_TEST_PORT", "18769"))
        auth_settings = {"password_login": False, "email_login": False}
        if password:
            from app.api.schemas import RequestContext, Role
            from app.auth.credentials import Credentials
            from app.auth.roles import resolve_role
            from app.db.migrate import upgrade
            from app.services.database_service import Database

            auth_url = "sqlite+pysqlite:///" + (root / "auth.db").as_posix()
            key = os.urandom(32)
            upgrade(auth_url)
            database = Database(auth_url, schema_mode="migrated")
            try:
                credentials = Credentials(database, key)
                admin = RequestContext(principal_id="fixture-admin", session_id="test", role=Role.ADMIN)
                credentials.provision(
                    admin,
                    email="author@example.test",
                    password=password,
                    principal_id="author",
                    role=Role.MANAGEMENT,
                    store_ids=["location-2"],
                )
                if "--invite-pipe" in sys.argv and sys.stdin.readline().strip() == "invite":
                    invitation = credentials.invite(
                        admin,
                        email="viewer@example.test",
                        principal_id="viewer",
                        role=resolve_role("viewer"),
                        store_ids=["location-2"],
                    )
                    print("invite=" + invitation.token.get_secret_value(), flush=True)
            finally:
                database.close()
            auth_settings.update(
                password_login=True,
                auth_origin=f"http://127.0.0.1:{port}",
                auth_allow_local_http=True,
                auth_database_url=SecretStr(auth_url),
                auth_key=SecretStr(key.hex()),
            )
        app = create_app(
            RuntimeSettings(
                _env_file=None,
                **auth_settings,
                database_url=SecretStr("sqlite+pysqlite:///" + (root / "runtime.db").as_posix()),
                state_dir=root / "state",
                grants_file=root / "grants.json",
                llm_provider="deterministic",
                candidate_database=root / "world.db",
                candidate_sha256=hashlib.sha256((root / "world.db").read_bytes()).hexdigest(),
                candidate_client_grants={name: ["client-1"] for name in tokens},
                candidate_inbox_database=root / "inbox.db",
            )
        )
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
            )
        )

        @app.post("/test-shutdown")
        def stop(request: Request):
            if request.headers.get("Authorization") != "Bearer " + tokens["reviewer"]:
                raise HTTPException(403)
            server.should_exit = True
            return {"stopping": True}

        server.run()
