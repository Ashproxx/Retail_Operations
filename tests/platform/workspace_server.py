"""Disposable synthetic browser acceptance server, never an active dataset launcher."""

import hashlib
import json
import os
import stat
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from fastapi import HTTPException, Request
from pydantic import SecretStr

from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.specialists.clients import Clients
from app.specialists.inbox import initialize


def serve_handoffs(app, admin):
    """Handle private parent-process requests only after the server is ready."""
    from app.auth.credentials import LOCAL_OPERATOR
    from app.auth.roles import resolve_role

    for stream in (sys.stdin, sys.stdout):
        mode = os.fstat(stream.fileno()).st_mode
        if not (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)):
            raise RuntimeError("Browser handoffs require private process pipes.")
    for line in sys.stdin:
        command = line.strip()
        credentials = app.state.password_auth.credentials
        if command == "invite":
            proof = credentials.invite(
                admin,
                email="viewer@example.test",
                principal_id="viewer",
                role=resolve_role("viewer"),
                store_ids=["location-2"],
            )
        elif command == "reset":
            proof = credentials.issue_handoff(admin, email="author@example.test", purpose="reset")
        elif command == "reenroll":
            proof = credentials.issue_handoff(
                admin.model_copy(update={"principal_id": LOCAL_OPERATOR}),
                email="author@example.test",
                purpose="reenroll",
                identity_verified=True,
            )
        else:
            raise ValueError("Unexpected browser fixture command.")
        sys.stdout.write(command + "=" + proof.token.get_secret_value() + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="retailops-workspace-") as directory:
        root = Path(directory)
        seed(root / "world.db", Config(date(2026, 12, 1), 2026, 12, operations_evidence=True), b"t" * 32)
        initialize(root / "inbox.db")
        pin = hashlib.sha256((root / "world.db").read_bytes()).hexdigest()
        with closing(Clients(root / "world.db", pin, {})) as tool:
            tool.index_documents(root / "knowledge")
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
                candidate_sha256=pin,
                candidate_knowledge_dir=root / "knowledge",
                candidate_client_grants={name: ["client-1"] for name in tokens},
                candidate_inbox_database=root / "inbox.db",
            )
        )
        if not password:
            # Separate synthetic ledger for testing real closing checks. This is
            # intentionally independent of the dated specialist report fixture.
            from datetime import timedelta

            from app.live_demo import actions, store, worker
            from app.live_demo.config import TZ
            from app.live_demo.config import Config as DailyConfig
            from app.live_demo.routes import install
            from app.local_workspace import apparel_catalog
            from app.ml import lifecycle, shopper_history, shopper_models

            daily = root / "daily.db"
            now = store.now_utc()
            scenario = DailyConfig(
                start_date=now.astimezone(TZ).date() - timedelta(days=1),
                opening_units=6,
                reorder_at=3,
            )
            store.initialize(
                daily, config=scenario, now=now, synthetic_catalog=apparel_catalog(root / "world.db")
            )
            for component in (actions, lifecycle, shopper_history, shopper_models):
                component.migrate(daily)
            worker.run_once(daily, now=now)
            install(app, daily)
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

        if password and "--handoff-pipe" in sys.argv:
            Thread(target=serve_handoffs, args=(app, admin), daemon=True).start()
        server.run()
