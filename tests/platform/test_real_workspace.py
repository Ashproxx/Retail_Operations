import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.schemas import Role
from app.enterprise.imports import SALES_COLUMNS
from app.real.ledger import Ledger, RealGrant, initialize
from app.real.server import create_app
from app.services.database_service import Database


@pytest.fixture
def ledger(tmp_path):
    (tmp_path / "stores.csv").write_text("store_id,client_id,name\nS1,A,One\nS2,A,Two\nS3,B,Other\n")
    (tmp_path / "products.csv").write_text("client_id,sku_id,name\nA,BLUE,Blue\nA,RED,Red\nB,BLUE,Blue\n")
    (tmp_path / "opening_stock.csv").write_text("store_id,sku_id,quantity\nS1,BLUE,12\nS1,RED,\nS2,BLUE,0\n")
    path = tmp_path / "ledger.sqlite"
    initialize(path, tmp_path)
    return path


def grant(role=Role.STORE_MANAGER, stores=None):
    token = secrets.token_urlsafe(35)
    return RealGrant(
        role=role,
        principal_id=role.value,
        token_sha256=hashlib.sha256(token.encode()).hexdigest(),
        client_ids=["A"],
        store_ids=stores or ["S1", "S3"],
    ), {"Authorization": "Bearer " + token}


@pytest.fixture
def workspace(ledger, monkeypatch):
    key = secrets.token_hex(32)
    monkeypatch.setenv("RETAILOPS_STREAM_HMAC_KEY", key)
    manager, headers = grant()
    with TestClient(create_app(ledger, [manager], coordinates=(19, 73)), headers=headers) as client:
        yield client, key


SCOPE = {"location_id": "S1", "client_id": "A", "sku_id": "BLUE"}
ENTRY = {**SCOPE, "kind": "sale", "txn_id": "sale-1", "quantity": 3}


def ask(client, text="Current stock", **kwargs):
    return client.post(
        "/api/supervisor/chat", json={**SCOPE, "message": text, "session_id": "test", **kwargs}
    )


def record(client, **kwargs):
    return client.post("/api/stock/entries", json={**ENTRY, **kwargs})


def test_live_balance_retry_return_and_restock(workspace):
    client, _ = workspace
    before = ask(client).json()
    assert before["measurements"]["stock"] == 12
    assert ask(client, "How many units sold?").json()["measurements"]["sold"] == 0
    with ThreadPoolExecutor(4) as pool:
        statuses = [r.json()["status"] for r in pool.map(lambda _: record(client), range(4))]
    assert statuses.count("inserted") == 1 and statuses.count("duplicate") == 3
    after = ask(client).json()
    assert after["measurements"]["stock"] == 9
    assert ask(client, "stock and sales").json()["measurements"] == {
        "stock": 9,
        "sold": 3,
        "returned": 0,
        "unknown": 0,
    }
    assert after["as_of"] > before["as_of"] and after["as_of"] in after["answer"]
    assert ask(client, "Show sales").json()["measurements"]["sold"] == 3
    assert record(client, quantity=1).status_code == 422
    assert record(client, txn_id="oversold", quantity=10).status_code == 422
    assert ask(client).json() == after
    assert record(client, txn_id="ret", kind="return", quantity=2).is_success
    assert record(client, txn_id="buy", kind="restock", quantity=8).is_success
    assert ask(client).json()["measurements"]["stock"] == 19
    assert ask(client, "Sales").json()["measurements"] == {"sold": 3, "returned": 2}
    assert record(client, txn_id="red", sku_id="RED").is_success
    assert ask(client, sku_id="RED").json()["measurements"]["stock"] is None
    assert ask(client, sku_id=None).json()["measurements"] == {
        "stock": None,
        "unknown": 1,
        "known_subtotal": 19,
    }


def test_signed_webhook_updates_same_positions(workspace, ledger):
    client, key = workspace
    day = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    payload = dict.fromkeys(SALES_COLUMNS)
    payload.update(
        txn_id="POS1",
        order_id="order1",
        store_id="S1",
        sku_id="BLUE",
        sale_date=day,
        sale_time="08:30:00",
        quantity=2,
        unit_price_inr=100,
        net_amount_inr=200,
        discount_pct=0,
    )

    def post(synthetic=False, sign=True):
        body = json.dumps({"payload": payload, "synthetic": synthetic}).encode()
        stamp = str(int(time.time()))
        signature = hmac.new(key.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return client.post(
            "/api/stream/ingest",
            content=body,
            headers={"X-Event-Timestamp": stamp, "X-Event-Signature": signature if sign else "invalid"},
        )

    assert post(sign=False).status_code == 401
    assert post(synthetic=True).status_code == 422
    assert post().status_code == 422
    assert ask(client).json()["measurements"]["stock"] == 12
    occurred = datetime.now(UTC)
    payload.update(sale_date=occurred.date().isoformat(), sale_time=occurred.timetz().isoformat())
    assert post().json()["status"] == "inserted"
    assert post().json()["status"] == "duplicate"
    assert ask(client).json()["measurements"]["stock"] == 10
    assert ask(client, "sales").json()["measurements"]["sold"] == 2
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT quantity,synthetic FROM sales_events").fetchall() == [(2, 0)]
    payload["store_id"] = "S3"
    assert post().status_code == 403


def test_scope_and_missing_sources(workspace, ledger):
    client, key = workspace
    options = client.get("/api/supervisor/options")
    assert key not in options.text and options.json()["locations"] == [
        {"id": "S1", "name": "One", "client_id": "A"}
    ]
    for store, client_id in [("S2", "A"), ("S3", "B"), ("S1", "B")]:
        assert ask(client, location_id=store, client_id=client_id).status_code == 403
        assert record(client, location_id=store, client_id=client_id).status_code == 403
    for question in ["HR attendance", "project tasks", "client tickets"]:
        assert ask(client, question).json()["status"] == "unavailable"
    for text in [
        "sales last week",
        "RED stock",
        "sales this quarter",
        "stock forecast",
        "net sales",
        "sales by product",
    ]:
        assert ask(client, text).json()["status"] == "clarification"
    assert ask(client, location_id=None).json()["status"] == "clarification"
    assert client.get("/api/specialists/clients/drafts").status_code == 404
    reader, headers = grant(Role.INVENTORY_MANAGER, ["S2"])
    with TestClient(create_app(ledger, [reader])) as other:
        assert other.get("/api/supervisor/options").status_code == 401
        assert ask(other).status_code == 401
        assert record(other).status_code == 401
        assert other.post("/api/stream/ingest", json={}).status_code == 401
        other.headers.update(headers)
        assert record(other, location_id="S2").status_code == 403
        assert ask(other, "sales", location_id="S2").status_code == 403
        assert ask(other, "stock and sales", location_id="S2").status_code == 403
        assert ask(other, location_id="S2").json()["measurements"]["stock"] == 0
        assert ask(other, location_id="S2", sku_id="RED").json()["measurements"]["stock"] is None


def test_open_meteo_only(workspace):
    client, _ = workspace

    def weather(request):
        assert request.url.host == "api.open-meteo.com"
        hour = datetime.now(UTC).strftime("%Y-%m-%dT%H:00")
        return httpx.Response(
            200,
            json={
                "hourly": {
                    "time": [hour],
                    "temperature_2m": [21.5],
                    "precipitation": [None],
                    "weather_code": [1],
                }
            },
        )

    client.app.state.candidate_supervisor.weather.transport = httpx.MockTransport(weather)
    result = ask(client, "weather").json()
    assert result["measurements"]["temperature_2m"] == 21.5 and "Open-Meteo" in result["answer"]


def test_real_import_fails_closed(ledger, tmp_path):
    legacy = Database("sqlite:///" + ledger.as_posix())
    with pytest.raises(ValueError, match="real store"):
        legacy.prepare_schema()
    legacy.close()
    with pytest.raises(FileExistsError):
        initialize(ledger, tmp_path)
    (tmp_path / "opening_stock.csv").write_text("store_id,sku_id,quantity\nS1,BLUE,1\nS1,BLUE,3\n")
    target = tmp_path / "invalid.db"
    with pytest.raises(ValueError):
        initialize(target, tmp_path)
    assert not target.exists()
    with sqlite3.connect(target) as db:
        db.execute("CREATE TABLE synthetic(id INTEGER)")
    with pytest.raises(ValueError):
        Ledger(target, [grant()[0]])
