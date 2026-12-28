"""Phase 4 acceptance against the same optional evidence as the local workspace."""

import hashlib
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from math import ceil, sqrt
from statistics import mean, pstdev

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.schemas import Role
from app.data_gen.generate import Config, World
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.contracts import CompanyWorkforceQuery
from app.specialists.employees import EmployeeAgent
from app.specialists.forecast import promotion_forecast, valid_delivery
from app.specialists.inventory import Inventory, InventoryAgent
from app.specialists.operations import Operations
from app.specialists.projects import ProjectAgent
from tests.platform.test_inventory_specialist import context as store_context
from tests.platform.test_inventory_specialist import query
from tests.platform.test_operations_specialists import GRANTS, context, copy_candidate, project, workforce


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    path = tmp_path_factory.mktemp("phase4") / "world.db"
    seed(path, Config(date(2026, 12, 23), months=12, operations_evidence=True), b"t" * 32)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_company_and_calendar(snapshot):
    company = CompanyWorkforceQuery(mode="company")
    with pytest.raises(ValidationError):
        CompanyWorkforceQuery(mode="company", client_id="client-1")
    with closing(Operations(*snapshot, GRANTS)) as ops:
        for role in Role:
            if role != Role.ADMIN:
                with pytest.raises(AccessDenied):
                    ops.employees(context(role), company)
        result = ops.employees(context(Role.ADMIN), company)
        assert result.metrics["roster_count"].value == 48
        assert result.metrics["unassigned_people"].value == 9
        assert result.metrics["next_7_day_capacity"].value == 48 * 32 - 2 * 24
        assert "private_cipher" not in result.model_dump_json()
        scoped = ops.employees(context(), workforce())
        assert scoped.metrics["next_7_day_capacity"].value == 80
        assert scoped.metrics["approved_leave_workdays_next_7"].value == 6
        days = [r.fields for r in scoped.rows if r.kind == "capacity_day"]
        assert days[2]["holiday_people"] == 4 and not days[2]["working_day"]
        assert [r.fields["allocated_hours"] for r in scoped.rows if r.kind == "allocation_week"] == [
            164,
            164,
            164,
            160,
        ]
        assert "assignment-2-" not in scoped.model_dump_json()


def test_project_values(snapshot):
    with closing(Operations(*snapshot, GRANTS)) as ops:
        result = ops.projects(context(), project())
        v = {k: m.value for k, m in result.metrics.items()}
        assert v["team_size"] == 4 and v["team_allocated_hours"] == 160
        assert v["next_7_day_assigned_capacity"] == 80
        assert v["planned_value"] == 32 * 4600000
        assert v["earned_value"] == 23 * 4600000
        assert v["actual_cost"] == 128500000
        assert v["spi"] == 23 / 32
        assert v["cpi"] == 23 * 4600000 / 128500000
        assert v["mean_cycle_days"] == pytest.approx(
            (177 - sum(1 + (8 * i + j) % 3 for i, n in enumerate([8, 7, 5, 3]) for j in range(n))) / 23
        )
        assert v["overdue_open_tasks"] == 9 and v["max_delay_days"] == 29
        assert v["rag"] == "amber"
        history = [r.fields for r in result.rows if r.kind == "task_event"]
        assert len(history) == 87 + 9 + 2 * 4  # original events, nine blocks and four close/reopen pairs
        assert [t["event"] for t in history if t["task_id"] == "task-1-3-1"] == [
            "opened",
            "started",
            "closed",
            "reopened",
            "closed",
        ]
        remaining = [r.fields["remaining_points"] for r in result.rows if r.kind == "burndown"]
        assert remaining[3:7] == [40, 35, 35, 30]  # one reopening offsets another task closing on day five
        assert remaining[-1] == 25
        assert any(a.code == "schedule_delay" for a in result.alerts)


def test_inconsistent_evidence(snapshot, tmp_path):
    def mutate(db):
        for key, field, value in [
            ("review-project-1", "booked_services_cents", 1),
            ("task-1-0-0", "started_on", None),
            ("attendance-005-00", "date", None),
            ("week-assignment-1-5-0", "end", None),
            ("leave-scenario-5", "start", None),
        ]:
            db.execute(
                "UPDATE world_records SET data=json_set(data,?,?) WHERE id=?", ("$." + field, value, key)
            )

    with closing(Operations(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as ops:
        r = ops.projects(context(), project())
        assert r.status == "insufficient_data"
        for name in ("mean_cycle_days", "actual_cost", "earned_value", "planned_value", "spi", "cpi", "rag"):
            assert r.metrics[name].value is None
        e = ops.employees(context(), workforce())
        assert e.metrics["recorded_attendance_hours"].value is None
        assert e.metrics["next_7_day_capacity"].value is None
        assert e.metrics["allocation_history_weeks"].value == 3


def test_overlapping_leave(snapshot, tmp_path):
    def mutate(db):
        db.execute("""UPDATE world_records SET data=json_set(data,'$.start','2026-12-23','$.end','2026-12-26')
            WHERE id='leave-005-0'""")

    with closing(Operations(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as ops:
        r = ops.employees(context(), workforce())
        assert r.metrics["approved_leave_workdays_next_7"].value == 6


def test_supplier_and_comparisons(snapshot):
    with closing(Inventory(*snapshot, GRANTS)) as inv:
        r = inv.run(store_context(), query())
        assert r.metrics["supplier_p90_lead_days"].value == 18
        assert r.metrics["supplier_verified_deliveries"].value == 24
        assert r.metrics["supplier_on_time_defect_free"].value <= r.metrics["supplier_on_time"].value
        for days in (7, 28, 56):
            assert isinstance(r.metrics[f"quantity_change_{days}d"].value, int)
        assert not valid_delivery({}, inv.as_of)
        history = [dict(quantity=18 if i < 3 else 10, promotion=i < 3) for i in range(28)]
        assert sum(promotion_forecast(history, date(2026, 11, 1))) == 164


def test_company_endpoint(snapshot, tmp_path):
    cfg = RuntimeSettings(
        _env_file=None,
        candidate_database=snapshot[0],
        candidate_sha256=snapshot[1],
        candidate_client_grants=GRANTS,
        database_url=SecretStr("sqlite:///" + str(tmp_path / "api.db")),
        state_dir=tmp_path / "state",
    )
    with TestClient(create_app(cfg)) as client:

        def token(p):
            return p + "-phase-four-workforce-test-token"

        client.app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token(p).encode()).hexdigest(),
                    principal_id=p,
                    role=role,
                    store_ids=[],
                )
                for p, role in [("admin", Role.ADMIN), ("manager", Role.MANAGEMENT)]
            ]
        )
        events = []
        client.app.state.runtime.audit.append = events.append

        def post(p):
            return client.post(
                "/api/specialists/employees",
                json={"mode": "company"},
                headers={"Authorization": "Bearer " + token(p)},
            )

        assert post("manager").status_code == 403
        assert events[-1].final_status == "denied"
        response = post("admin")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert response.json()["metrics"]["next_7_day_unassigned_capacity"]["value"] == pytest.approx(
            9 * 32 + 35 * 6.4
        )
        assert not events[-1].fields_accessed


def test_incomplete_calendar_and_sprint(snapshot, tmp_path):
    def mutate(db):
        db.execute("DELETE FROM world_records WHERE id='calendar-employee-005'")
        db.execute("UPDATE world_records SET data=json_remove(data,'$.end') WHERE id='sprint-1-3'")

    with closing(Operations(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as ops:
        r = ops.projects(context(), project())
        assert r.status == "insufficient_data"
        for name in ("next_7_day_assigned_capacity", "velocity", "rag"):
            assert r.metrics[name].value is None
        assert not any(r.kind == "burndown" for r in r.rows)


@pytest.mark.parametrize(
    "probability,late,rating", [(0.2, False, "green"), (0.2, True, "amber"), (0.75, False, "red")]
)
def test_schedule_risk_independent_of_capacity(snapshot, tmp_path, probability, late, rating):
    def mutate(db):
        db.execute(
            "UPDATE world_records SET data=json_set(data,'$.probability',?) WHERE id='risk-1'", (probability,)
        )
        db.execute(
            "UPDATE world_records SET data=json_set(data,'$.required_hours_week',80) WHERE id='project-1'"
        )
        if not late:
            db.execute("""UPDATE world_records SET data=json_set(data,'$.baseline_due','2026-12-24')
                WHERE id LIKE 'task-1-%' AND json_extract(data,'$.status')='blocked'""")

    with closing(Operations(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as ops:
        result = ops.projects(context(), project())
        assert result.metrics["rag"].value == rating
        assert result.metrics["overdue_open_tasks"].value == (9 if late else 0)
        if not late:
            assert result.metrics["spi"].value == 1


def test_supplier_fallback(snapshot, tmp_path):
    def mutate(db):
        db.execute(
            "UPDATE world_records SET data=json_set(data,'$.received_on',null) WHERE id LIKE 'delivery-1-%'"
        )

    with closing(Inventory(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as inv:
        result = inv.run(store_context(), query())
        assert result.metrics["lead_time_used"].value == 6
        assert result.metrics["lead_time_used"].sources == ["sku"]
        assert len(result.sources["rejected_deliveries"].record_ids) == 24
        assert "supplier_on_time" not in result.metrics


def test_three_independent_agents_http_and_supervisor(snapshot, tmp_path):
    cfg = RuntimeSettings(
        _env_file=None,
        candidate_database=snapshot[0],
        candidate_sha256=snapshot[1],
        candidate_client_grants=GRANTS,
        candidate_private_key=SecretStr((b"t" * 32).hex()),
        supervisor_provider="rules",
        database_url=SecretStr("sqlite:///" + str(tmp_path / "api.db")),
        state_dir=tmp_path / "state",
    )
    with TestClient(create_app(cfg)) as client:
        state = client.app.state
        token = "admin-phase-four-acceptance-test-token"
        state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(token.encode()).hexdigest(),
                    principal_id="admin",
                    role=Role.ADMIN,
                    store_ids=[],
                )
            ]
        )
        events = []
        state.runtime.audit.append = events.append
        registry = state.candidate_registry
        assert registry is state.candidate_supervisor.registry
        agents = {"inventory": InventoryAgent, "employees": EmployeeAgent, "projects": ProjectAgent}
        assert len({id(registry._owners[k]) for k in agents}) == 3
        assert len({id(registry._owners[k].engine) for k in agents}) == 3
        assert state.candidate_employees._private_key
        for key, cls in agents.items():
            owner = registry._owners[key]
            assert type(owner) is cls
            assert registry._handlers[key][1].__self__ is owner
            if key != "employees":
                assert not hasattr(owner, "_private_key")
        _, _, staff, _ = state.candidate_projects._read("client-1", "project-1")
        assert staff and all(set(r["data"]) == {"capacity_hours_week"} for r in staff)

        def post(url, body):
            response = client.post(url, json=body, headers={"Authorization": "Bearer " + token})
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert all(
                word not in response.text
                for word in ("private_cipher", "salary_cents_month", "@example.test")
            )
            return response.json()

        item = {"client_id": "client-1", "sku_id": "sku-001", "location_id": "location-2"}
        scope = {"client_id": "client-1", "project_id": "project-1"}
        cases = [
            (
                "inventory",
                item,
                "Show ABC and XYZ classification, safety stock and supplier reliability",
                ["abc_class", "xyz_class", "safety_stock", "supplier_on_time"],
            ),
            (
                "employees",
                scope,
                "Show attendance, skills, holidays and allocation history",
                [
                    "recorded_attendance_hours",
                    "holiday_workdays_next_7",
                    "billable hours",
                    "People by recorded skill",
                ],
            ),
            (
                "projects",
                scope,
                "What is earned value, cycle time and team allocation?",
                ["earned_value", "mean_cycle_days", "team_allocated_hours"],
            ),
        ]
        for agent, selection, message, outputs in cases:
            direct = post("/api/specialists/" + agent, selection)
            assert direct["status"] == "success" and direct["agent"] == agent
            assert events[-1].agents_called == [agent]
            answer = post("/api/supervisor/chat", dict(selection, message=message, session_id=agent))
            assert answer["plan"] == [agent] and answer["status"] == "success"
            assert answer["results"][agent]["metrics"] == direct["metrics"]
            assert all(key in answer["answer"] for key in outputs)
            assert events[-1].agents_called == [agent]
            assert all(source.startswith(agent + "/") for source in answer["sources"])
        combined = post(
            "/api/supervisor/chat", {**scope, **item, "message": "Inventory, workforce and project risks"}
        )
        assert combined["plan"] == list(agents) and combined["status"] == "success"
        assert {step["agent"] for step in combined["steps"]} == set(agents)
        assert any(c["id"] == "cross.capacity_gap" for c in combined["claims"])
        assert events[-1].agents_called == list(agents)
        assert not combined["operational_write_performed"]


def test_independent_roles_and_grants(snapshot):
    with (
        closing(EmployeeAgent(*snapshot, GRANTS)) as employee,
        closing(ProjectAgent(*snapshot, GRANTS)) as delivery,
    ):
        employee.grants.clear()
        with pytest.raises(AccessDenied):
            employee.run(context(), workforce())
        assert delivery.run(context(), project()).status == "success"
        assert not hasattr(delivery, "_private_key")
        assert not hasattr(delivery, "employees")
        assert not hasattr(employee, "projects")


def test_inventory_arithmetic_against_raw_rows(snapshot):
    with closing(InventoryAgent(*snapshot, GRANTS)) as tool:
        result = tool.run(store_context(), query(demand_change=0.2))
    with closing(sqlite3.connect(snapshot[0].as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        history = db.execute(
            "SELECT * FROM world_sales WHERE sku_id='sku-001' AND location_id='location-2' ORDER BY day DESC LIMIT 120"
        ).fetchall()[::-1]
        ranked = db.execute(
            """SELECT sku_id,SUM(revenue_cents) AS sales FROM world_sales s
            JOIN world_records r ON s.sku_id=r.id
            WHERE r.client_id='client-1' AND s.location_id='location-2' AND day>=date(?,'-90 days') AND day<?
            GROUP BY sku_id ORDER BY sales DESC,sku_id""",
            (result.as_of.isoformat(),) * 2,
        ).fetchall()
    values = {k: m.value for k, m in result.metrics.items()}
    preceding = next(i for i, r in enumerate(ranked) if r["sku_id"] == "sku-001")
    share = sum(r["sales"] for r in ranked[:preceding]) / sum(r["sales"] for r in ranked)
    assert values["abc_class"] == ("A" if share < 0.8 else "B" if share < 0.95 else "C")
    recent = history[-28:]
    quantities = [r["quantity"] for r in recent]
    cv = pstdev(quantities) / mean(quantities)
    assert values["xyz_class"] == ("X" if cv <= 0.5 else "Y" if cv <= 1 else "Z")
    safety = ceil(1.65 * pstdev(quantities) * sqrt(18))
    assert values["safety_stock"] == safety
    assert values["reorder_point"] == ceil(mean(quantities) * 18 + safety)
    assert values["stockout_days_28"] == sum(r["unmet"] > 0 for r in recent) == 0
    assert values["unmet_units_28"] == sum(r["unmet"] for r in recent)
    for days in (7, 28, 56):
        for column in ("quantity", "revenue_cents"):
            assert values[f"{column}_change_{days}d"] == sum(r[column] for r in history[-days:]) - sum(
                r[column] for r in history[-2 * days : -days]
            )
    actual = [r.fields for r in result.rows if r.kind == "sales_day"]
    assert [r["closing"] for r in actual] == [r["closing"] for r in recent]
    projections = [r.fields for r in result.rows if r.kind == "stock_projection"]
    assert len(projections) == 14
    for i, day in enumerate(projections, 1):
        assert day["date"] == (result.as_of + timedelta(days=i - 1)).isoformat()
        demand = ceil(sum(quantities) * i / 28)
        assert day["baseline_closing"] - day["baseline_shortfall"] == values["on_hand"] - demand
    assert projections[-1]["scenario_shortfall"] == values["what_if_shortfall"]
    assert projections[-1]["promotion_shortfall"] == values["promotion_shortfall_14_days"]


def test_refresh_preserves_project_dates_and_events():
    anchor = date(2026, 12, 23)

    def records(today):
        world = World(Config(today, operations_evidence=True, operations_anchor=anchor))
        return {
            r["id"]: r["data"]
            for r in world.records
            if r["kind"] in {"task", "sprint", "milestone", "project"}
        }

    assert records(anchor) == records(anchor + timedelta(days=16))


@pytest.mark.parametrize(
    "key,field,value",
    [
        ("task-1-3-1", "reopened_on", "2027-01-01"),
        ("risk-1", "probability", None),
        ("milestone-1-0", "due", None),
    ],
)
def test_invalid_risk_or_event_evidence_is_not_green(snapshot, tmp_path, key, field, value):
    def mutate(db):
        db.execute("UPDATE world_records SET data=json_set(data,?,?) WHERE id=?", ("$." + field, value, key))

    with closing(ProjectAgent(*copy_candidate(snapshot, tmp_path, mutate), GRANTS)) as agent:
        result = agent.run(context(), project())
        assert result.metrics["rag"].value is None and result.status == "insufficient_data"
        if field == "reopened_on":
            assert not any(row.kind == "burndown" for row in result.rows)
            assert result.metrics["earned_value"].value is None


def test_capacity_capped_and_attendance_reconciled(snapshot, tmp_path):
    def mutate(db):
        db.execute("UPDATE world_records SET data=json_set(data,'$.hours_week',56) WHERE id='assignment-1-7'")

    altered = copy_candidate(snapshot, tmp_path, mutate)
    with (
        closing(EmployeeAgent(*altered, GRANTS)) as employees,
        closing(ProjectAgent(*altered, GRANTS)) as projects,
    ):
        result = employees.run(context(), workforce())
        project_result = projects.run(context(), project())
        assert result.metrics["overallocated_current"].value == 1
        assert result.metrics["scoped_weekly_allocation"].value == 176
        assert project_result.metrics["team_allocated_hours"].value == 176
        assert result.metrics["holiday_workdays_next_7"].value == 4
        assert (
            result.metrics["next_7_day_assigned_capacity"].value
            == project_result.metrics["next_7_day_assigned_capacity"].value
            == 80
        )
        with closing(sqlite3.connect(altered[0].as_uri() + "?mode=ro", uri=True)) as db:
            total = db.execute("""SELECT sum(json_extract(data,'$.hours')) FROM world_records
                  WHERE kind='attendance' AND json_extract(data,'$.employee_id') IN
                  (SELECT json_extract(data,'$.employee_id') FROM world_records
                   WHERE kind='assignment' AND json_extract(data,'$.project_id')='project-1')""").fetchone()[
                0
            ]
        assert result.metrics["recorded_attendance_hours"].value == total > 0
