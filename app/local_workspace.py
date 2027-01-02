"""Explicit setup and loopback launch of the unified, synthetic RetailOps workspace."""

import argparse
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
from contextlib import closing, contextmanager
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from pydantic import SecretStr

from app.api.schemas import RequestContext, Role
from app.auth.credentials import Credentials
from app.business import store as planning
from app.data_gen import ledger, reconciliation
from app.data_gen.completeness import validate_coverage
from app.data_gen.generate import Config
from app.data_gen.seed import seed, validate
from app.db.migrate import upgrade
from app.integration.cli import private_write
from app.integration.config import RuntimeSettings
from app.live_demo import actions, store
from app.live_demo.config import TZ, load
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
    """Share public SKU labels and home stores without copying private records."""
    with ledger.read_only(world) as db:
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


def active_dataset(data: Path, private: Path) -> tuple[Path, str]:
    """Resolve the pinned generation. The original snapshot pin is never replaced."""
    pointer = private / "active.json"
    if pointer.exists():
        selected = json.loads(pointer.read_text())
        if not re.fullmatch("[a-f0-9]{32}", selected["revision"]):
            raise ValueError("Invalid local workspace revision.")
        folder, digest = data / "revisions" / selected["revision"], selected["sha256"]
    else:
        folder, digest = data, (private / "snapshot.sha256").read_text().strip()
    for relative in ("apparel.db", "daily.db", "knowledge/chroma.sqlite3"):
        if not (folder / relative).is_file():
            raise FileNotFoundError(f"Missing {relative}. Initialize a new workspace or restore your backup.")
    if file_hash(folder / "apparel.db") != digest:
        raise ValueError("Apparel snapshot changed. Restore the verified original.")
    history = folder / reconciliation.HISTORY
    pin = private / "history.sha256"
    expected = (
        selected.get("history_sha256")
        if pointer.exists()
        else (pin.read_text().strip() if pin.exists() else None)
    )
    if expected or history.exists() or folder != data or ledger.is_aligned(folder / "daily.db"):
        if not history.is_file() or file_hash(history) != expected:
            raise ValueError("Operation history changed. Restore the verified generation.")
    return folder, digest


@contextmanager
def launcher_lock(private: Path):
    """Keep serve and catch-up mutually exclusive, including across processes and crashes."""
    with closing(sqlite3.connect(private / "launcher-lock.db", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("Stop the local server or wait for the active catch-up to finish.") from exc
        yield


def catch_up(data: Path, private: Path = PRIVATE) -> dict:
    """Build a new verified pair offline. Publication switches a single private pointer."""
    if not data.is_dir():
        raise ValueError("Unexpected daily simulation. Supply the local workspace folder.")
    with launcher_lock(private):
        current, _ = active_dataset(data, private)
        daily, world = current / "daily.db", current / "apparel.db"
        with ledger.read_only(daily) as db:
            scenario = store.state(db, "config")
        if scenario["scenario"] != "local-workspace":
            raise ValueError("Unexpected daily simulation.")
        key = bytes.fromhex((private / "world.key").read_text().strip())
        validate(world, key)
        previous_config = reconciliation.configuration(world)
        coverage = validate_coverage(world, previous_config)
        manifest = ledger.manifest(world)
        previous = date.fromisoformat(manifest["as_of"])
        anchor = date.fromisoformat(manifest.get("sales_anchor", manifest["as_of"]))
        today = store.now_utc().astimezone(TZ).date()
        if today < previous:
            raise ValueError("Cannot move the workspace backwards.")
        aligned = ledger.is_aligned(daily)
        if aligned:
            report = ledger.reconcile(world, daily)
            if (
                previous == today
                and manifest.get("operations_evidence")
                and manifest.get("client_documents") == 1
                and (current / reconciliation.HISTORY).exists()
            ):
                report["coverage"] = coverage
                return {"status": "current", **report}
        elif current != data or scenario["version"] != "seasonal-v1" or manifest.get("operations_evidence"):
            raise ValueError("Unrecognized or inconsistent daily ledger.")
        config = Config(
            today,
            manifest["seed"],
            manifest["months"],
            operations_evidence=True,
            sales_anchor=anchor,
            operations_anchor=previous_config.operations_anchor or previous,
            finalized_anchor=previous_config.finalized_origin,
        )
        revisions = data / "revisions"
        revisions.mkdir(exist_ok=True)
        revision = secrets.token_hex(16)
        with TemporaryDirectory(dir=revisions) as stage:
            pending = Path(stage) / revision
            pending.mkdir(mode=0o700)
            digest, report = _dataset(pending, config, key, previous=current, aligned=aligned)
            pending.rename(revisions / revision)
        # A failure before replacement leaves the old generation and its digest usable.
        with TemporaryDirectory(dir=private) as stage:
            pointer = Path(stage) / "active.json"
            private_write(
                pointer,
                json.dumps(
                    {
                        "revision": revision,
                        "sha256": digest,
                        "history_sha256": file_hash(revisions / revision / reconciliation.HISTORY),
                    }
                ),
            )
            pointer.replace(private / "active.json")
        return {"status": "extended" if aligned else "transitioned", "revision": revision, **report}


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
    today = store.now_utc().astimezone(TZ).date()
    print(f"Generating 18 months of synthetic apparel data as of {today}.", flush=True)
    digest, _ = _dataset(data, Config(today, operations_evidence=True), world_key)
    inbox.initialize(data / "inbox.db")
    planning.migrate(data / "planning.db")
    passwords = create_accounts(data / "auth.db", auth_key)
    private_write(
        private / "accounts.txt", "".join(f"{email}  {value}\n" for email, value in passwords.items())
    )
    private_write(private / "snapshot.sha256", digest)
    private_write(private / "history.sha256", file_hash(data / reconciliation.HISTORY))


def _dataset(
    data: Path, config: Config, key: bytes, *, previous: Path | None = None, aligned: bool = False
) -> tuple[str, dict]:
    world, daily = data / "apparel.db", data / "daily.db"
    seed(world, config, key)
    coverage = validate_coverage(world, config)
    (data / "coverage.json").write_text(json.dumps(coverage, sort_keys=True), encoding="utf-8")
    reconciliation.project(data, config, previous)
    if previous:
        ledger.check_history(previous / "apparel.db", world)
    digest = file_hash(world)
    clients = Clients(world, digest, {})
    try:
        indexed = clients.index_documents(data / "knowledge")
    finally:
        clients.close()
    print(f"Indexed {indexed} sample document chunks.", flush=True)
    if aligned and previous:
        with ledger.read_only(previous / "daily.db") as db, closing(sqlite3.connect(daily)) as target:
            db.backup(target)
    else:
        scenario = load().model_copy(
            update={
                "version": store.APPAREL_LEDGER,
                "scenario": "local-workspace",
                "seed": config.seed,
                "products_per_store": 96,
                "start_date": (config.sales_anchor or config.as_of) - timedelta(days=7),
            }
        )
        store.initialize(daily, config=scenario, synthetic_catalog=apparel_catalog(world))
        for component in (actions, lifecycle, shopper_history, shopper_models):
            component.migrate(daily)
    report = ledger.project(world, daily, store.now_utc())
    report["coverage"] = coverage
    return digest, report


def settings(data: Path, private: Path, port: int) -> RuntimeSettings:
    active, digest = active_dataset(data, private)
    for relative in ("auth.db", "planning.db", "inbox.db"):
        if not (data / relative).is_file():
            raise FileNotFoundError(f"Missing {relative}. Initialize a new workspace or restore your backup.")
    if not ledger.is_aligned(active / "daily.db"):
        raise ValueError("This local demo has independent sales. Run app.local_workspace catch-up first.")
    ledger.reconcile(active / "apparel.db", active / "daily.db")
    config = reconciliation.configuration(active / "apparel.db")
    if (
        config.as_of != store.now_utc().astimezone(TZ).date()
        or not (active / reconciliation.HISTORY).exists()
    ):
        raise ValueError("Run app.local_workspace catch-up before opening the website.")
    validate_coverage(active / "apparel.db", config)
    return RuntimeSettings(
        _env_file=ROOT / ".env",
        schema_mode="legacy",
        database_url=SecretStr(url(active / "daily.db")),
        state_dir=data / "runtime",
        business_database=data / "planning.db",
        grants_file=None,
        email_login=False,
        password_login=True,
        auth_allow_local_http=True,
        auth_origin=f"http://127.0.0.1:{port}",
        auth_database_url=SecretStr(url(data / "auth.db")),
        auth_key=SecretStr((private / "auth.key").read_text().strip()),
        candidate_database=active / "apparel.db",
        candidate_sha256=digest,
        candidate_private_key=SecretStr((private / "world.key").read_text().strip()),
        candidate_knowledge_dir=active / "knowledge",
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
    install_retail(api, config.candidate_database.parent / "daily.db")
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
    if args.command == "catch-up":
        print(json.dumps(catch_up(DATA, PRIVATE), sort_keys=True))
        return
    with launcher_lock(PRIVATE):
        config = settings(DATA, PRIVATE, args.port)
        print(
            f"RetailOps at {config.auth_origin}/models with {config.supervisor_provider} routing.", flush=True
        )
        uvicorn.run(application(config, DATA), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
