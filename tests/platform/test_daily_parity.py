"""Verify real password sessions, daily briefings and cited supervisor answers together."""

from datetime import date, timedelta

import pyotp
from fastapi.testclient import TestClient

from app import local_workspace
from app.data_gen.ledger import read_only
from app.live_demo import store
from app.live_demo.routes import install
from app.main import create_app

CHAT = "/api/supervisor/chat"
SALES = "What were yesterday's net sales and how much stock is on hand?"
CLIENTS = {"client-1", "client-2", "client-3"}
ROLES = {
    "admin": ("Admin", {"inventory", "projects", "clients", "employees"}, CLIENTS),
    "reviewer": ("Manager", {"projects", "clients", "employees"}, CLIENTS),
    "hr": ("HR", {"employees", "projects"}, {"client-1"}),
    "viewer": ("Viewer", {"projects", "clients"}, {"client-1"}),
}


def sign_in(client, email, password):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    begin = client.post("/api/password/begin", json={"email": email, "password": password})
    assert begin.status_code == 200
    proof = {"challenge": begin.json()["challenge"]}
    setup = client.post("/api/password/setup", json=proof)
    assert setup.status_code == 200
    code = pyotp.TOTP(setup.json()["setup_key"]).now()
    enrollment = client.post("/api/password/enroll", json={**proof, "code": code})
    assert enrollment.status_code == 200
    client.headers["X-CSRF-Token"] = client.cookies["retailops_csrf"]


def chat(client, message, **selection):
    response = client.post(CHAT, json={"message": message, **selection})
    assert response.status_code == 200
    answer = response.json()
    assert answer["routing"] == "local_rules"
    assert answer["selection"] == selection
    assert not answer["operational_write_performed"]
    return answer


def assert_denied(answer):
    assert answer["status"] == "denied"
    assert not answer["results"] and not answer["claims"] and not answer["sources"]
    assert not any(step["cached"] for step in answer["steps"])


def check_inventory(client, selection, as_of, day, sales, stocks):
    answer = chat(client, SALES, **selection)
    assert answer["status"] == "success", answer["answer"]
    assert answer["plan"] == ["inventory"]
    result = answer["results"]["inventory"]
    assert result["as_of"] == as_of and as_of in answer["answer"]
    assert sales and stocks
    expected = {
        "previous_day_date": day,
        "previous_day_sold_units": sum(row["units"] for row in sales.values()),
        "previous_day_revenue_cents": sum(row["revenue_cents"] for row in sales.values()),
        "on_hand": sum(row["on_hand"] for row in stocks.values()),
    }
    # The same selection and date must reconcile across SQL, reports and the assistant.
    daily = client.post(
        "/api/specialists/dashboard", json={**selection, "section": "sales", "start": day, "end": day}
    )
    assert daily.status_code == 200
    row = daily.json()["rows"][0]
    assert row["day"] == day and row["units"] == expected["previous_day_sold_units"]
    assert row["revenue_paise"] == expected["previous_day_revenue_cents"]
    counts = client.post("/api/specialists/dashboard", json={**selection, "section": "inventory"})
    assert counts.status_code == 200
    assert counts.json()["metrics"][0]["value"] == expected["on_hand"]
    assert sum(r["on_hand"] for r in counts.json()["rows"]) == expected["on_hand"]
    claims = {claim["id"]: claim for claim in answer["claims"]}
    for key, value in expected.items():
        claim = claims[f"inventory.{key}"]
        assert result["metrics"][key]["value"] == claim["value"] == value
        source = "inventory/stock" if key == "on_hand" else "inventory/previous_day"
        assert source in claim["sources"]
        assert str(value) in claim["text"]
        assert claim["text"] + " [" + ", ".join(claim["sources"]) + "]" in answer["answer"]
    sources = answer["sources"]
    assert sorted(sources["inventory/previous_day"]["record_ids"]) == sorted(
        f"sale:{sku}:{location}:{day}" for sku, location in sales
    )
    assert sorted(sources["inventory/stock"]["record_ids"]) == sorted(row["id"] for row in stocks.values())
    return result


def reconcile_briefing(client, data, as_of):
    response = client.get("/api/demo/briefing")
    assert response.status_code == 200
    briefing = response.json()
    assert briefing["coverage"] == "complete"
    day = (date.fromisoformat(as_of) - timedelta(days=1)).isoformat()
    unified = client.get("/api/briefing").json()
    assert unified["date"] == briefing["date"] == day
    assert unified["retail"] == briefing
    with read_only(data / "daily.db") as db:
        balances = {
            (sku, location): balance
            for sku, location, balance in db.execute(
                "SELECT sku_id, store_id, sum(stock_delta) FROM demo_events "
                "WHERE business_date <= ? GROUP BY sku_id, store_id",
                (day,),
            )
        }
        threshold = store.state(db, "config")["reorder_at"]
        daily_changes = {
            (sku, store_id): delta
            for sku, store_id, delta in db.execute(
                "SELECT sku_id,store_id,coalesce(sum(stock_delta),0) FROM demo_events "
                "WHERE business_date=? AND kind!='opening' AND synthetic=1 GROUP BY sku_id,store_id",
                (day,),
            )
        }
    assert briefing["reorder_at"] == threshold
    assert briefing["hours_recorded"] == briefing["hours_expected"] == 10
    for flagged in briefing["low_stock"]:
        assert flagged["name"]
        movement = daily_changes.get((flagged["sku"], flagged["store"]), 0)
        assert flagged["opening_units"] + movement == flagged["units"]
    assert briefing["known_stock_pairs"] == len(balances)
    assert {(row["sku"], row["store"]): row["units"] for row in briefing["low_stock"]} == {
        pair: units for pair, units in balances.items() if units <= threshold
    }
    units = revenue = 0
    closing = {}
    for client_id in sorted(CLIENTS):
        selection = {"client_id": client_id}
        with read_only(data / "apparel.db") as db:
            sales = {
                (row["sku_id"], row["location_id"]): row
                for row in db.execute(
                    "SELECT sku_id, location_id, quantity-returns AS units, revenue_cents, closing "
                    "FROM world_sales s JOIN world_records r ON s.sku_id=r.id "
                    "WHERE r.kind='sku' AND r.client_id=? AND s.day=? "
                    "AND s.location_id=json_extract(r.data,'$.home_location')",
                    (client_id, day),
                )
            }
            stocks = {
                (row["sku_id"], row["location_id"]): row
                for row in db.execute(
                    "SELECT id, json_extract(data,'$.sku_id') AS sku_id, "
                    "json_extract(data,'$.location_id') AS location_id, json_extract(data,'$.on_hand') AS on_hand "
                    "FROM world_records WHERE kind='stock' AND client_id=? AND json_extract(data,'$.as_of')=?",
                    (client_id, as_of),
                )
            }
        # Only home stores have a movement ledger. Portfolio stock also includes opening-only locations.
        for pair, row in sales.items():
            assert row["closing"] == stocks[pair]["on_hand"]
            closing[pair] = row["closing"]
        result = check_inventory(client, selection, as_of, day, sales, stocks)
        response = client.post("/api/specialists/inventory", json={**selection, "mode": "portfolio"})
        assert response.status_code == 200
        assert response.json() == result
        units += result["metrics"]["previous_day_sold_units"]["value"]
        revenue += result["metrics"]["previous_day_revenue_cents"]["value"]
        if client_id == "client-1":
            pair = max(sales, key=lambda key: sales[key]["units"])
            item = {"sku_id": pair[0], "location_id": pair[1]}
            check_inventory(
                client, {**selection, **item}, as_of, day, {pair: sales[pair]}, {pair: stocks[pair]}
            )
            assert_denied(chat(client, SALES, client_id="client-2", **item))
    assert closing == balances
    assert (units, revenue) == (briefing["net_units"], briefing["net_paise"])


def test_new_workspace_real_sessions_and_daily_evidence(tmp_path, monkeypatch):
    # A disposable world with its own secrets and no inherited local .env or network inference.
    monkeypatch.setattr(local_workspace, "ROOT", tmp_path)
    monkeypatch.setenv("RETAILOPS_SUPERVISOR_PROVIDER", "rules")
    now = store.now_utc()
    for module in ("app.live_demo.store", "app.live_demo.routes", "app.enterprise.briefing"):
        monkeypatch.setattr(f"{module}.now_utc", lambda: now)
    data, private = tmp_path / "data", tmp_path / "private"
    local_workspace.initialize(data, private)
    settings = local_workspace.settings(data, private, 8005)
    app = create_app(settings)
    install(app, data / "daily.db")
    passwords = dict(line.split() for line in (private / "accounts.txt").read_text().splitlines())
    origin = str(settings.auth_origin)
    headers = {"Origin": origin, "X-RetailOps-Request": "1"}
    with TestClient(app, base_url=origin, headers=headers) as client:
        assert client.get("/api/supervisor/options").status_code == 401
        assert client.post(CHAT, json={"message": SALES, "client_id": "client-1"}).status_code == 401
        for principal, (label, agents, grants) in ROLES.items():
            email = principal + "@example.test"
            sign_in(client, email, passwords[email])
            response = client.get("/api/supervisor/options")
            assert response.status_code == 200
            choices = response.json()
            assert choices["target_role"] == label and choices["principal_id"] == principal
            assert {row["id"]: set(row["agents"]) for row in choices["clients"]} == dict.fromkeys(
                grants, agents
            )
            if principal == "admin":
                reconcile_briefing(client, data, choices["as_of"])
            else:
                assert not choices["skus"] and not choices["locations"]
                assert_denied(chat(client, SALES, client_id="client-1"))
                assert (
                    client.post(
                        "/api/specialists/inventory", json={"client_id": "client-1", "mode": "portfolio"}
                    ).status_code
                    == 403
                )
                projects = chat(client, "Show projects", client_id="client-1")
                assert projects["status"] == "success"
                assert set(projects["sources"]["projects/portfolio"]["record_ids"]) == {
                    row["id"] for row in choices["projects"] if row["client_id"] == "client-1"
                }
                for other in CLIENTS - grants:
                    assert_denied(chat(client, "Show projects", client_id=other))
