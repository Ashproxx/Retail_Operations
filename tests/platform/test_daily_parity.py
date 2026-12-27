"""Verify real password sessions, the daily ledger and scoped specialists together."""

import pyotp
from fastapi.testclient import TestClient

from app import local_workspace
from app.data_gen.ledger import read_only
from app.live_demo.routes import install
from app.main import create_app

ROLES = {
    "admin": ("Admin", {"inventory", "projects", "clients", "employees"}, 3),
    "reviewer": ("Manager", {"projects", "clients", "employees"}, 3),
    "hr": ("HR", {"employees", "projects"}, 1),
    "viewer": ("Viewer", {"projects", "clients"}, 1),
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


def reconcile_briefing(client, data):
    response = client.get("/api/demo/briefing")
    assert response.status_code == 200
    briefing = response.json()
    assert briefing["coverage"] == "complete"
    unified = client.get("/api/briefing").json()
    assert unified["date"] == briefing["date"]
    assert unified["retail"]["net_paise"] == briefing["net_paise"]
    units = revenue = 0
    for number in (1, 2, 3):
        payload = {"client_id": f"client-{number}", "mode": "portfolio"}
        response = client.post("/api/specialists/inventory", json=payload)
        assert response.status_code == 200
        metrics = response.json()["metrics"]
        assert metrics["previous_day_date"]["value"] == briefing["date"]
        with read_only(data / "apparel.db") as db:
            expected = db.execute(
                "SELECT sum(quantity-returns), sum(revenue_cents) FROM world_sales s JOIN world_records r ON s.sku_id=r.id WHERE r.client_id=? AND s.day=?",
                (payload["client_id"], briefing["date"]),
            ).fetchone()
            stock = db.execute(
                "SELECT sum(json_extract(data,'$.on_hand')) FROM world_records WHERE kind='stock' AND client_id=?",
                (payload["client_id"],),
            ).fetchone()[0]
        assert metrics["on_hand"]["value"] == stock
        assert tuple(expected) == (
            metrics["previous_day_sold_units"]["value"],
            metrics["previous_day_revenue_cents"]["value"],
        )
        units += metrics["previous_day_sold_units"]["value"]
        revenue += metrics["previous_day_revenue_cents"]["value"]
    assert (units, revenue) == (briefing["net_units"], briefing["net_paise"])


def test_new_workspace_real_sessions_and_daily_evidence(tmp_path, monkeypatch):
    # A disposable world with its own secrets and no inherited local .env or network inference.
    monkeypatch.setattr(local_workspace, "ROOT", tmp_path)
    monkeypatch.setenv("RETAILOPS_SUPERVISOR_PROVIDER", "rules")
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
        for principal, (label, agents, count) in ROLES.items():
            email = principal + "@example.test"
            sign_in(client, email, passwords[email])
            response = client.get("/api/supervisor/options")
            assert response.status_code == 200
            choices = response.json()
            assert choices["target_role"] == label and choices["principal_id"] == principal
            assert len(choices["clients"]) == count
            assert all(set(row["agents"]) == agents for row in choices["clients"])
            if principal == "admin":
                reconcile_briefing(client, data)
            else:
                assert (
                    client.post(
                        "/api/specialists/inventory", json={"client_id": "client-1", "mode": "portfolio"}
                    ).status_code
                    == 403
                )
