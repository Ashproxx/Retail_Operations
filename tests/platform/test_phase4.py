"""Phase 4 acceptance against the same optional evidence as the local workspace."""

import hashlib
from contextlib import closing
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.api.schemas import Role
from app.data_gen.generate import Config
from app.data_gen.seed import seed
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.contracts import CompanyWorkforceQuery
from app.specialists.forecast import promotion_forecast, valid_delivery
from app.specialists.inventory import Inventory
from app.specialists.operations import Operations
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
        assert len([r for r in result.rows if r.kind == "task_event"]) == 87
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
