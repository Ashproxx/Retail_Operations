import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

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


def test_return_receipt_and_parallel_consumption(workspace):
    client, _ = workspace
    assert record(client, kind="return", txn_id="unmatched", quantity=50).status_code == 422
    assert record(client).is_success
    assert record(client, kind="return", txn_id="too-many", quantity=50).status_code == 422
    assert record(client, txn_id="sale-2").is_success
    assert record(client, kind="return", txn_id="unclear").status_code == 422

    def refund(identity):
        return record(client, kind="return", txn_id=identity, sale_txn_id="sale-1", quantity=2)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(refund, ["first", "second"]))
    assert sorted(r.status_code for r in responses) == [200, 422]
    winner = "first" if responses[0].is_success else "second"
    assert refund(winner).json()["status"] == "duplicate"
    assert ask(client).json()["measurements"]["stock"] == 8
    assert (
        record(client, kind="return", txn_id="other", sku_id="RED", sale_txn_id="sale-2").status_code == 422
    )


def test_only_admin_can_authorize_older_exception_and_quarantine(ledger):
    manager, headers = grant()
    admin, approval = grant(Role.ADMIN)
    with TestClient(create_app(ledger, [manager, admin]), headers=headers) as client:
        exception = {
            "reference": "old-ticket",
            "reason": "Verified pre-import paper slip",
            "basis": "pre_import",
            "condition": "damaged",
            "destination": "quarantine",
        }
        body = {**ENTRY, "kind": "return", "txn_id": "ret-old", "exception": exception}
        url = "/api/stock/entries"
        assert client.post(url, json=body).status_code == 403
        damaged = {**body, "exception": {**exception, "destination": "sellable"}}
        assert client.post(url, json=damaged, headers=approval).status_code == 422
        assert client.post(url, json=body, headers=approval).json()["status"] == "inserted"
        assert client.post(url, json=body, headers=approval).json()["status"] == "duplicate"
        assert client.post(url, json={**body, "txn_id": "reuse"}, headers=approval).status_code == 422
        assert record(client, txn_id="old-ticket").status_code == 422
        assert ask(client).json()["measurements"]["stock"] == 12
        assert ask(client, "sales today").json()["measurements"]["returned"] == 3
        history = client.get(url, params=SCOPE).json()["movements"]
        assert history[0]["quarantined"] == 3 and history[0]["units"] == 0
        assert record(client).is_success
        assert record(client, kind="return", txn_id="ret-new", sale_txn_id="sale-1").is_success
        older = {
            **body,
            "txn_id": "another",
            "exception": {
                **exception,
                "condition": "intact",
                "destination": "sellable",
                "reference": "other-ticket",
            },
        }
        assert client.post(url, json=older, headers=approval).is_success
        assert ask(client).json()["measurements"]["stock"] == 15


def test_stock_paraphrases_and_separate_sales_watermark(workspace):
    client, _ = workspace
    assert record(client).is_success
    before = ask(client, "sales").json()
    assert record(client, txn_id="purchase", kind="restock", quantity=7).is_success
    assert ask(client, "sales").json() == before
    for text in ("Can I see current inventory?", "What is my stock right now?", "My client’s stock"):
        assert ask(client, text).json()["measurements"]["stock"] == 16
    assert ask(client, "stock for SKU BLUE in store S1").json()["measurements"]["stock"] == 16
    assert ask(client, "Show current stock for SKU BLUE at store S1.").json()["measurements"]["stock"] == 16
    assert ask(client, "stock for SKU RED in store S1").json()["status"] == "clarification"
    response = ask(client, "net sales last quarter").json()
    assert "unavailable" in response["answer"] and response["measurements"] == {}
    assert ask(client, "units sold yesterday").json()["status"] == "unavailable"
    assert ask(client, "units sold today").json()["status"] == "partial"
    assert ask(client, "net units today").json()["measurements"]["net_units"] == 3
    assert "Oldest position update" in ask(client, sku_id=None).json()["answer"]


def test_late_pos_sales_use_scoped_local_day(ledger, tmp_path):
    (tmp_path / "stores.csv").write_text(
        "store_id,client_id,name,timezone\nS1,A,One,Asia/Tokyo\nS2,A,Two,America/New_York\nS3,B,Other,UTC\n"
    )
    db_path = tmp_path / "zones.sqlite"
    initialize(db_path, tmp_path)
    manager, headers = grant()
    zone = ZoneInfo("Asia/Tokyo")
    midnight = datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    with sqlite3.connect(db_path) as db:
        opened = (midnight - timedelta(days=3)).astimezone(UTC).isoformat()
        db.execute("UPDATE real_ledger SET opened=?", (opened,))
    with TestClient(create_app(db_path, [manager]), headers=headers) as client:
        from types import SimpleNamespace

        instance = client.app.state.realtime.ingestor
        assert instance.zone("S2").key == "America/New_York"
        ctx = client.app.state.runtime.auth.authenticate(headers["Authorization"].split()[1], "test")
        for index, (when, units) in enumerate([(midnight - timedelta(seconds=1), 4), (midnight, 3)]):
            event = SimpleNamespace(
                synthetic=False,
                payload={
                    "store_id": "S1",
                    "txn_id": f"late-{index}",
                    "sku_id": "BLUE",
                    "sale_date": str(when.date()),
                    "sale_time": str(when.time()),
                    "quantity": units,
                },
            )
            instance.ingest(event, ctx)
        assert record(client, kind="return", txn_id="refund", sale_txn_id="late-0", quantity=1).is_success
        previous = ask(client, "How many units were sold yesterday?").json()
        assert previous["measurements"] == {"sold": 4, "returned": 0}
        assert "Asia/Tokyo" in previous["answer"]
        assert ask(client, "Sales today").json()["measurements"] == {"sold": 3, "returned": 1}
        assert ask(client, "Sales yesterday", sku_id="RED").json()["measurements"]["sold"] == 0
        assert ask(client, "Sales yesterday", location_id="S2").status_code == 403
        assert ask(client, "Sales yesterday and today").json()["status"] == "clarification"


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


def test_store_rollups_match_scoped_scan_across_restart(ledger):
    manager, headers = grant(stores=["S1", "S2"])
    with TestClient(create_app(ledger, [manager]), headers=headers) as client:
        assert record(client).is_success
        assert record(client, txn_id="refund", kind="return", quantity=2).is_success
        assert record(client, txn_id="purchase", kind="restock", quantity=5).is_success
        assert record(client, txn_id="other", sku_id="RED", quantity=4).is_success
        before = ask(client, "stock and sales", sku_id=None).json()
        assert before["measurements"] == {
            "stock": None,
            "unknown": 1,
            "known_subtotal": 16,
            "sold": 7,
            "returned": 2,
        }
        assert (
            ask(client, "stock", location_id="S2", sku_id=None).json()["measurements"]["known_subtotal"] == 0
        )
    with TestClient(create_app(ledger, [manager]), headers=headers) as client:
        assert ask(client, "stock and sales", sku_id=None).json() == before
        with sqlite3.connect(ledger) as db:
            db.execute("DELETE FROM store_totals WHERE store='S1'")
        assert ask(client, "stock and sales", sku_id=None).json() == before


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


@pytest.mark.parametrize("count,units,expected", [(0, 0, 0), (12, 3, 9)])
def test_unknown_stock_review_preserves_movements(ledger, count, units, expected):
    manager, headers = grant()
    reviewer, approval_headers = grant(Role.ADMIN)
    outsider, other_headers = grant(Role.INVENTORY_MANAGER, ["S2"])
    # A count includes movements through its exact timestamp. Model a delayed submission
    # explicitly, even when two requests share the same operating system clock tick.
    counted = datetime.now(UTC) - timedelta(minutes=5)
    with sqlite3.connect(ledger) as db:
        opened = (counted - timedelta(hours=1)).isoformat()
        db.execute("UPDATE real_ledger SET opened=?", (opened,))
        db.execute("UPDATE positions SET updated=?", (opened,))
    with TestClient(create_app(ledger, [manager, reviewer, outsider]), headers=headers) as client:
        scope = {"location_id": "S1", "client_id": "A"}
        path = "/api/stock/counts"
        pending = client.get("/api/stock/missing", params=scope).json()
        assert [p["sku"] for p in pending["positions"]] == ["RED"]
        counted_at = counted.isoformat()
        if units:
            later = record(client, sku_id="RED", quantity=units)
            assert later.is_success and datetime.fromisoformat(later.json()["as_of"]) > counted
        body = {
            **scope,
            "sku_id": "RED",
            "quantity": count,
            "counted_at": counted_at,
            "reason": "Shelf count",
        }
        assert client.post(path, json=body, headers=other_headers).status_code == 403
        preview = client.post(path, json=body).json()
        assert preview["proposed_stock"] == expected and preview["later_movements"] == -units
        assert ask(client, sku_id="RED").json()["measurements"]["stock"] is None
        review = f"{path}/{preview['id']}"
        assert client.get(review, headers=other_headers).status_code == 403
        assert client.get(review, headers=approval_headers).json()["adjusted"] == expected
        approve = review + "/approve"
        assert client.post(approve).status_code == 403
        assert client.post(approve, headers=approval_headers).json()["stock"] == expected
        assert client.post(approve, headers=approval_headers).json()["status"] == "duplicate"
        assert client.get("/api/stock/missing", params=scope).json()["positions"] == []
        assert ask(client, sku_id=None).json()["measurements"]["stock"] == expected + 12
        assert ask(client, sku_id="RED").json()["measurements"]["stock"] == expected
        assert (
            client.get(
                "/api/stock/entries", params={**scope, "sku_id": "RED"}, headers=other_headers
            ).status_code
            == 403
        )
        rows = client.get("/api/stock/entries", params={**scope, "sku_id": "RED"}).json()["movements"]
        assert sum(r["units"] for r in rows) == -units
        with sqlite3.connect(ledger) as db:
            assert db.execute("SELECT opening FROM positions WHERE sku='RED' AND store='S1'").fetchone() == (
                None,
            )
        instance = client.app.state.realtime.ingestor
        ctx = client.app.state.runtime.auth.authenticate(headers["Authorization"].split()[1], "test")
        from app.real.ledger import Entry

        event = Entry(**{**ENTRY, "txn_id": "late-POS", "sku_id": "RED"})
        instance.record(ctx, event, occurred=counted_at)
        assert ask(client, sku_id="RED").json()["measurements"]["stock"] == expected
        assert ask(client, "sales", sku_id="RED").json()["measurements"]["sold"] == units + 3


def test_count_includes_a_sale_at_the_exact_count_time(workspace):
    client, _ = workspace
    when = record(client, sku_id="RED").json()["as_of"]
    preview = client.post(
        "/api/stock/counts",
        json={**SCOPE, "sku_id": "RED", "counted_at": when, "quantity": 6, "reason": "Physical shelf count"},
    ).json()
    assert preview["later_movements"] == 0 and preview["proposed_stock"] == 6


def test_count_preview_expires_on_intervening_movement(ledger):
    manager, headers = grant()
    reviewer, approval_headers = grant(Role.ADMIN)
    with TestClient(create_app(ledger, [manager, reviewer]), headers=headers) as client:
        body = {
            **SCOPE,
            "sku_id": "RED",
            "quantity": 10,
            "counted_at": datetime.now(UTC).isoformat(),
            "reason": "Shelf count",
        }
        path = "/api/stock/counts"
        preview = client.post(path, json=body).json()
        assert record(client, sku_id="RED").is_success
        assert client.post(f"{path}/{preview['id']}/approve", headers=approval_headers).status_code == 422
        assert ask(client, sku_id="RED").json()["measurements"]["stock"] is None


def test_per_store_forecast_is_opt_in_and_isolated(ledger):
    manager, headers = grant(stores=["S1", "S2"])
    seen = []

    def mock(request):
        seen.append(request.url.params["latitude"])
        hour = datetime.now(UTC).strftime("%Y-%m-%dT%H:00")
        return httpx.Response(
            200,
            json={
                "hourly": {"time": [hour], "temperature_2m": [19], "precipitation": [0], "weather_code": [1]}
            },
        )

    with TestClient(
        create_app(ledger, [manager], store_coordinates={"S1": (19, 73), "S2": (20, 75)}), headers=headers
    ) as client:
        for connector in client.app.state.candidate_supervisor.mapped.values():
            connector.transport = httpx.MockTransport(mock)
        for store in ("S1", "S2", "S1"):
            result = ask(client, "weather", location_id=store).json()
            assert f"Store {store}" in result["answer"]
        assert seen == ["19.0", "20.0"]
        assert ask(client, "weather", location_id="S3", client_id="B").status_code == 403


def test_invalid_timezones_and_ambiguous_pos_hours_are_rejected(ledger, tmp_path):
    from types import SimpleNamespace

    stores = tmp_path / "stores.csv"

    def store_file(tz):
        stores.write_text(f"store_id,client_id,name,timezone\nS1,A,One,{tz}\nS2,A,Two,UTC\nS3,B,Other,UTC\n")

    path = tmp_path / "custom-zone.sqlite"
    store_file("Missing/Zone")
    with pytest.raises(ValueError, match="timezone"):
        initialize(path, tmp_path)
    assert not path.exists()
    store_file("America/New_York")
    initialize(path, tmp_path)
    manager, headers = grant()
    with TestClient(create_app(path, [manager]), headers=headers) as client:
        instance = client.app.state.realtime.ingestor
        ctx = client.app.state.runtime.auth.authenticate(headers["Authorization"].split()[1], "test")
        for day, clock in (("2024-11-03", "01:30:00"), ("2024-03-10", "02:30:00")):
            event = SimpleNamespace(
                synthetic=False,
                payload={
                    "store_id": "S1",
                    "sale_date": day,
                    "sale_time": clock,
                    "sku_id": "BLUE",
                    "txn_id": "test-ambiguous",
                    "quantity": 1,
                },
            )
            with pytest.raises(ValueError, match="UTC offset"):
                instance.ingest(event, ctx)
        assert ask(client).json()["measurements"]["stock"] == 12


def test_count_and_history_permissions_and_invalid_clock(ledger):
    manager, headers = grant()
    reader, read_headers = grant(Role.INVENTORY_MANAGER)
    analyst, analysis_headers = grant(Role.ANALYST)
    body = {
        **SCOPE,
        "sku_id": "RED",
        "counted_at": datetime.now(UTC).isoformat(),
        "quantity": 6,
        "reason": "Physical shelf count",
    }
    with TestClient(create_app(ledger, [manager, reader, analyst])) as client:
        url = "/api/stock/counts"
        assert client.post(url, json=body).status_code == 401
        assert client.get("/api/stock/entries", params=SCOPE).status_code == 401
        for auth in (read_headers, analysis_headers):
            assert client.post(url, json=body, headers=auth).status_code == 403
            assert client.get("/api/stock/entries", params=SCOPE, headers=auth).status_code == 403
        assert (
            client.get(
                "/api/stock/missing", params={"client_id": "A", "location_id": "S1"}, headers=analysis_headers
            ).status_code
            == 403
        )
        for stamp in (
            datetime.now().replace(tzinfo=None).isoformat(),
            (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            (datetime.now(UTC) - timedelta(days=1)).isoformat(),
        ):
            assert client.post(url, json={**body, "counted_at": stamp}, headers=headers).status_code == 422
        assert client.post(url, json={**body, "sku_id": "BLUE"}, headers=headers).status_code == 422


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
