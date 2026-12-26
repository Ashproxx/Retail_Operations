"""Explicit setup and loopback launch of the unified, synthetic RetailOps workspace."""

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from pydantic import SecretStr

from app.api.schemas import RequestContext, Role
from app.auth.credentials import Credentials
from app.business import store as planning
from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.db.migrate import upgrade
from app.integration.cli import private_write
from app.integration.config import RuntimeSettings
from app.live_demo import actions, store
from app.live_demo.config import TZ, load
from app.live_demo.worker import run_once
from app.ml import lifecycle, shopper_history, shopper_models
from app.services.database_service import Database
from app.specialists import inbox
from app.specialists.clients import Clients

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / ".retailops" / "local-workspace"
PRIVATE = ROOT / "secrets" / "local-workspace"
ACCOUNTS = {"admin": Role.ADMIN, "reviewer": Role.MANAGEMENT, "hr": Role.HR_ADMIN, "viewer": Role.ANALYST}
DEFAULT_PORT = 8005


def url(path: Path) -> str:
    return "sqlite+pysqlite:///" + path.resolve().as_posix()


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def create_accounts(path: Path, key: bytes) -> dict[str, str]:
    """Provision only new synthetic users. Each owner enrolls their own authenticator."""
    upgrade(url(path))
    database = Database(url(path), schema_mode="migrated")
    operator = RequestContext(principal_id="local-setup", session_id="provision", role=Role.ADMIN)
    passwords = {}
    try:
        credentials = Credentials(database, key)
        for principal, role in ACCOUNTS.items():
            email = f"{principal}@example.test"
            passwords[email] = secrets.token_urlsafe(22)
            credentials.provision(
                operator,
                email=email,
                password=passwords[email],
                principal_id=principal,
                role=role,
                store_ids=["location-2", "location-3"],
            )
    finally:
        database.close()
    return passwords


def apparel_catalog(world: Path) -> dict:
    """Share public SKU labels and home stores only. The ledger simulates its own events."""
    with closing(sqlite3.connect(world.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        catalog = {
            identity: (name, {})
            for identity, name in db.execute(
                "SELECT id, json_extract(data,'$.name') FROM world_records "
                "WHERE kind='location' AND json_extract(data,'$.type')='store' ORDER BY id"
            )
        }
        for sku, raw in db.execute("SELECT id,data FROM world_records WHERE kind='sku' ORDER BY id"):
            data = json.loads(raw)
            fields = {k: data[k] for k in ("category", "size", "color")}
            fields["style_name"] = data["name"]
            catalog[data["home_location"]][1][sku] = (fields, data["price_cents"])
    return catalog


def catch_up(path: Path) -> None:
    """Manual catch-up for this demo only. Never start a scheduled worker."""
    yesterday = store.now_utc().astimezone(TZ).date() - timedelta(days=1)
    with store.connect(path) as db:
        if store.state(db, "config")["scenario"] != "local-workspace":
            raise ValueError("Unexpected daily simulation.")
    while run_once(path, through=yesterday, max_slots=250)["slots"] == 250:
        pass


def initialize(data: Path, private: Path) -> None:
    """New stores only. Never overwrite credentials, approvals, or a previous snapshot."""
    if data.exists() or private.exists():
        raise FileExistsError("Local workspace already exists. Use serve to reopen it.")
    data.parent.mkdir(parents=True, exist_ok=True)
    private.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=data.parent) as stage, TemporaryDirectory(dir=private.parent) as keys:
        pending = Path(stage) / "workspace"
        locked = Path(keys) / "private"
        locked.mkdir(mode=0o700)
        pending.mkdir(mode=0o700)
        if os.name == "nt":
            # Apply a user-only ACL before writing any local passwords or key material.
            import csv

            identity = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"], text=True)
            sid = next(csv.reader(identity.splitlines()))[-1]
            subprocess.run(
                ["icacls.exe", str(locked), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
        _populate(pending, locked)
        locked.rename(private)
        pending.rename(data)


def _populate(data: Path, private: Path) -> None:
    world_key, auth_key = secrets.token_bytes(32), secrets.token_bytes(32)
    private_write(private / "world.key", world_key.hex())
    private_write(private / "auth.key", auth_key.hex())
    world = data / "apparel.db"
    today = store.now_utc().astimezone(TZ).date()
    print(f"Generating 18 months of synthetic apparel data as of {today}.", flush=True)
    seed(world, Config(today, 2026, 18), world_key)
    digest = file_hash(world)
    clients = Clients(world, digest, {})
    try:
        indexed = clients.index_documents(data / "knowledge")
    finally:
        clients.close()
    print(f"Indexed {indexed} sample document chunks.", flush=True)
    inbox.initialize(data / "inbox.db")
    planning.migrate(data / "planning.db")
    daily = data / "daily.db"
    scenario = load().model_copy(
        update={
            "scenario": "local-workspace",
            "products_per_store": 96,
            "start_date": today - timedelta(days=7),
        }
    )
    store.initialize(daily, config=scenario, synthetic_catalog=apparel_catalog(world))
    for component in (actions, lifecycle, shopper_history, shopper_models):
        component.migrate(daily)
    catch_up(daily)
    passwords = create_accounts(data / "auth.db", auth_key)
    private_write(
        private / "accounts.txt", "".join(f"{email}  {value}\n" for email, value in passwords.items())
    )
    private_write(private / "snapshot.sha256", digest)


def settings(data: Path, private: Path, port: int) -> RuntimeSettings:
    for relative in (
        "apparel.db",
        "auth.db",
        "daily.db",
        "planning.db",
        "inbox.db",
        "knowledge/chroma.sqlite3",
    ):
        if not (data / relative).is_file():
            raise FileNotFoundError(f"Missing {relative}. Initialize a new workspace or restore your backup.")
    digest = (private / "snapshot.sha256").read_text().strip()
    if file_hash(data / "apparel.db") != digest:
        raise ValueError("Apparel snapshot changed. Restore the verified original.")
    return RuntimeSettings(
        _env_file=ROOT / ".env",
        schema_mode="legacy",
        database_url=SecretStr(url(data / "daily.db")),
        state_dir=data / "runtime",
        business_database=data / "planning.db",
        grants_file=None,
        email_login=False,
        password_login=True,
        auth_allow_local_http=True,
        auth_origin=f"http://127.0.0.1:{port}",
        auth_database_url=SecretStr(url(data / "auth.db")),
        auth_key=SecretStr((private / "auth.key").read_text().strip()),
        candidate_database=data / "apparel.db",
        candidate_sha256=digest,
        candidate_private_key=SecretStr((private / "world.key").read_text().strip()),
        candidate_knowledge_dir=data / "knowledge",
        candidate_inbox_database=data / "inbox.db",
        candidate_client_grants={
            "reviewer": ["client-1", "client-2", "client-3"],
            "hr": ["client-1"],
            "viewer": ["client-1"],
        },
    )


def application(config: RuntimeSettings, data: Path):
    from app.live_demo.routes import install as install_retail
    from app.main import create_app
    from app.ml_dashboard.routes import install as install_dashboard

    if not (ROOT / "web/dist/index.html").is_file():
        raise FileNotFoundError("Run npm run build:workspace before serving the application.")
    api = create_app(config)
    install_retail(api, data / "daily.db")
    install_dashboard(api)
    return api


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "serve", "catch-up"))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.command == "init":
        initialize(DATA, PRIVATE)
        print("Workspace initialized. Local login details are in secrets/local-workspace/accounts.txt.")
        return
    config = settings(DATA, PRIVATE, args.port)
    if args.command == "catch-up":
        catch_up(DATA / "daily.db")
        return
    print(f"RetailOps at {config.auth_origin}/models with {config.supervisor_provider} routing.", flush=True)
    uvicorn.run(application(config, DATA), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
