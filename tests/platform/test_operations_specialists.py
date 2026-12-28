"""Scoped SQL evidence, missingness and private/model boundary acceptance."""

import hashlib
import json
import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from app.api.schemas import RequestContext, Role
from app.auth.crypto import SecretCorrupted, Secrets
from app.data_gen.generate import Config, World
from app.data_gen.models import WorldRecord
from app.integration.config import RuntimeSettings
from app.main import create_app
from app.security.policy import AccessDenied, Grant, TokenAuthenticator
from app.specialists.contracts import ProjectQuery, SpecialistResult, WorkforceQuery
from app.specialists.errors import CandidateChanged, PrivateFieldsUnavailable
from app.specialists.inventory import Inventory
from app.specialists.operations import Operations
from app.specialists.planning import suggest_method
from app.specialists.registry import Registry, audited
from tests.platform.test_inventory_specialist import candidate as candidate

GRANTS = {"manager": ["client-1"], "hr": ["client-1"], "analyst": ["client-1"]}


def context(role=Role.MANAGEMENT, principal="manager"):
    return RequestContext(role=role, principal_id=principal, session_id="specialist-test", store_ids=[])


def workforce(**kwargs):
    return WorkforceQuery(**{"client_id": "client-1", "project_id": "project-1", **kwargs})


def project(**kwargs):
    return ProjectQuery(**{"client_id": "client-1", "project_id": "project-1", **kwargs})


@pytest.fixture
def operations(candidate):
    tool = Operations(*candidate, GRANTS, b"t" * 32)
    yield tool
    tool.close()


def copy_candidate(candidate, tmp_path, mutate):
    """Operator-pinned adverse fixture; never changes the original candidate."""
    path = tmp_path / "altered.db"
    shutil.copyfile(candidate[0], path)
    with sqlite3.connect(path) as db:
        mutate(db)
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_workforce_leave_calendar_and_scoped_capacity(operations, candidate):
    result = operations.employees(context(), workforce())
    values = {name: m.value for name, m in result.metrics.items()}
    assert result.status == "success" and result.confidence is None
    assert result.source == "SYNTHETIC" and result.as_of.isoformat() == "2026-12-01"
    assert result.snapshot_fingerprint == operations.fingerprint
    assert values["roster_count"] == 4
    assert values["nominal_weekly_capacity"] == values["scoped_weekly_allocation"] == 160
    assert values["next_7_day_capacity"] == values["next_7_day_assigned_capacity"] == 96
    assert values["approved_leave_workdays_next_7"] == 8
    assert values["planned_load_ratio"] == 1
    assert values["unallocated_scoped_hours"] == 0
    for name in (
        "attrition_risk",
        "sustained_burnout",
        "actual_utilisation",
        "annual_leave_balance",
        "company_bench_cost",
    ):
        assert values[name] is None
    calendar = [r.fields for r in result.rows if r.kind == "capacity_day"]
    assert len(calendar) == 7
    assert calendar[0]["available_people"] == 2 and calendar[-1]["available_people"] == 4
    assert calendar[4]["capacity_hours"] == 0 and calendar[4]["working_day"] is False
    assert any(r.kind == "skill" for r in result.rows)
    assert all("employee-009" not in source.record_ids for source in result.sources.values())
    raw = result.model_dump_json()
    assert all(
        word not in raw
        for word in ("private_cipher", "salary_cents", "@example.test", "Synthetic consultant")
    )
    assert hashlib.sha256(candidate[0].read_bytes()).hexdigest() == candidate[1]


def test_project_metrics_burndown_and_cross_tool_capacity(operations):
    result = operations.projects(context(), project())
    values = {name: m.value for name, m in result.metrics.items()}
    assert result.status == "success" and result.confidence is None
    assert values["task_count"] == 32 and values["blocked_count"] == 9
    assert values["velocity"] == 28.75 and values["scope_added_fraction"] == 0
    assert values["mean_lead_days"] == pytest.approx(177 / 23)
    assert values["mean_cycle_days"] is None and values["defect_density"] is None
    assert values["recorded_remaining_points"] == 45
    assert values["remaining_sprint_equivalents"] == pytest.approx(45 / 28.75)
    assert values["highest_open_risk_score"] == pytest.approx(2.8)
    assert values["rag"] == "amber"
    assert values["method_suggestion"] == "Kanban" and values["suggested_wip_limit"] == 3
    assert (
        values["next_7_day_assigned_capacity"]
        == operations.employees(context(), workforce()).metrics["next_7_day_assigned_capacity"].value
    )
    assert {a.code for a in result.alerts} >= {"capacity_gap", "falling_velocity"}
    for name in ("planned_value", "earned_value", "actual_cost", "spi", "cpi", "cocomo_ii"):
        assert values[name] is None
    burndown = [r.fields for r in result.rows if r.kind == "burndown"]
    assert len(burndown) == 14 and burndown[0]["remaining_points"] == 40
    assert burndown[-1]["remaining_points"] == 25
    assert len([r for r in result.rows if r.kind == "milestone"]) == 3
    assert len([r for r in result.rows if r.kind == "blocker"]) == 9
    assert {r.code for r in result.recommendations} >= {
        "retrospective_recorded_delivery",
        "review_scope_and_blockers",
    }
    broken = result.model_dump()
    broken["rows"][0]["sources"] = ["invented"]
    with pytest.raises(ValidationError):
        SpecialistResult.model_validate(broken)


@pytest.mark.parametrize(
    "who,selection,method",
    [
        (context(Role.EMPLOYEE), workforce(), "employees"),
        (context(Role.ANALYST), workforce(), "employees"),
        (context(Role.HR_ADMIN, "ungranted"), workforce(), "employees"),
        (context(), workforce(client_id="client-2", project_id="project-2"), "employees"),
        (context(), workforce(project_id="project-2"), "employees"),
        (context(Role.TEAM_LEAD), project(), "projects"),
        (context(), project(project_id="project-2"), "projects"),
        (context(Role.ANALYST, "ungranted"), project(), "projects"),
    ],
)
def test_direct_tools_enforce_roles_and_client_project_scope(operations, who, selection, method):
    with pytest.raises(AccessDenied):
        getattr(operations, method)(who, selection)


def test_private_fields_at_rest_and_bound_to_each_employee(operations, candidate):
    """Compare every stored employee to the original fictional generator, without editing the snapshot."""
    original = World(Config(operations.as_of, seed=2026, months=12))
    expected = {row["id"]: row["data"] for row in original.records if row["kind"] == "employee"}
    with operations.engine.connect() as db:
        assert db.exec_driver_sql("PRAGMA query_only").scalar_one() == 1
        rows = db.execute(
            select(WorldRecord.id, WorldRecord.data).where(WorldRecord.kind == "employee")
        ).all()
    assert len(rows) == len(expected) == 48
    cipher = Secrets(b"t" * 32)
    private = {"display_name", "email", "salary_cents_month"}
    for employee_id, stored in rows:
        sealed = stored.pop("private_cipher")
        source = expected[employee_id]
        assert stored == {k: v for k, v in source.items() if k not in private}
        assert json.loads(cipher.open(employee_id, "world-pii", sealed)) == {k: source[k] for k in private}
        other = "employee-002" if employee_id == "employee-001" else "employee-001"
        with pytest.raises(SecretCorrupted):
            cipher.open(other, "world-pii", sealed)
        with pytest.raises(SecretCorrupted):
            cipher.open(employee_id, "email", sealed)
    raw = candidate[0].read_bytes()
    assert all(f'"{field}":'.encode() not in raw for field in private)
    assert b"Synthetic consultant " not in raw and b"@example.test" not in raw
    assert hashlib.sha256(raw).hexdigest() == candidate[1]


def test_only_hr_admin_can_read_individual_private_fields(operations, monkeypatch):
    opened = []
    decrypt = Secrets.open

    def record_open(self, account, field, value):
        opened.append((account, field))
        return decrypt(self, account, field, value)

    monkeypatch.setattr(Secrets, "open", record_open)
    query = workforce(mode="private", employee_id="employee-005")
    for role in set(Role) - {Role.HR_ADMIN}:
        with pytest.raises(AccessDenied):
            operations.employees(context(role, "hr"), query)
    with pytest.raises(AccessDenied):
        operations.employees(context(Role.HR_ADMIN, "ungranted"), query)
    hr = context(Role.HR_ADMIN, "hr")
    operations.employees(hr, workforce())
    assert opened == []
    operations.employees(hr, query)
    assert opened == [("employee-005", "world-pii")]


def test_private_fields_require_scoped_hr_and_valid_key(operations, candidate):
    query = workforce(mode="private", employee_id="employee-005")
    result = operations.employees(context(Role.HR_ADMIN, "hr"), query)
    assert result.rows[0].fields == {
        "employee_id": "employee-005",
        "display_name": "Synthetic consultant 005",
        "email": "consultant005@example.test",
        "salary_cents_month": 5150000,
    }
    assert list(result.sources) == ["employee"]
    with pytest.raises(AccessDenied):
        operations.employees(
            context(Role.HR_ADMIN, "hr"), workforce(mode="private", employee_id="employee-009")
        )
    for key in (None, b"w" * 32):
        tool = Operations(*candidate, GRANTS, key)
        try:
            with pytest.raises(PrivateFieldsUnavailable):
                tool.employees(context(Role.HR_ADMIN, "hr"), query)
        finally:
            tool.close()
    with pytest.raises(ValueError, match="32 bytes"):
        Operations(*candidate, GRANTS, b"short")


def test_decrypted_malformed_private_payload_fails_closed(candidate, tmp_path):
    cipher = Secrets(b"t" * 32).seal(
        "employee-005", "world-pii", json.dumps({"email": "malformed@example.test"})
    )

    def change(db):
        db.execute(
            "UPDATE world_records SET data=json_set(data, '$.private_cipher', ?) WHERE id='employee-005'",
            (cipher,),
        )

    altered = copy_candidate(candidate, tmp_path, change)
    tool = Operations(*altered, GRANTS, b"t" * 32)
    try:
        with pytest.raises(PrivateFieldsUnavailable):
            tool.employees(
                context(Role.HR_ADMIN, "hr"), workforce(mode="private", employee_id="employee-005")
            )
    finally:
        tool.close()


@pytest.mark.parametrize("missing", ["task", "sprint", "risk", "assignment"])
def test_missing_project_evidence_never_turns_green(candidate, tmp_path, missing):
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute(
            "UPDATE world_records SET kind='archived' WHERE kind=? AND json_extract(data,'$.project_id')='project-1'",
            (missing,),
        ),
    )
    tool = Operations(*altered, GRANTS)
    try:
        result = tool.projects(context(), project())
        assert result.status == "insufficient_data" and result.metrics["rag"].value is None
        if missing in {"task", "sprint"}:
            assert not any(r.kind == "burndown" for r in result.rows)
        if missing == "assignment":
            workforce_result = tool.employees(context(), workforce())
            assert workforce_result.status == "insufficient_data"
            assert "next_7_day_capacity" not in workforce_result.metrics
    finally:
        tool.close()


def test_registry_catalog_strict_inputs_private_exclusion_and_audit(operations, candidate):
    inventory = Inventory(*candidate, GRANTS)
    events = []
    registry = Registry(inventory, operations.employee_agent, operations.project_agent, events.append)
    try:
        catalog = registry.catalog()
        assert set(catalog) == {"inventory", "employees", "projects"}
        arguments = catalog["employees"]["arguments"]
        assert "employee_id" not in arguments["properties"]
        assert arguments["properties"]["mode"]["const"] == "aggregate"
        result = registry.invoke("employees", context(), workforce().model_dump(exclude_none=True))
        assert result.status == "success" and events[-1].actor_id == "manager"
        assert events[-1].fields_accessed == [] and events[-1].subject_ids
        for arguments in (
            {"sql": "SELECT private_cipher FROM world_records"},
            {"role": "ADMIN"},
            {"mode": "private", "employee_id": "employee-005"},
        ):
            with pytest.raises(ValidationError):
                registry.invoke(
                    "employees", context(Role.HR_ADMIN, "hr"), {"client_id": "client-1", **arguments}
                )
            assert events[-1].final_status == "invalid" and events[-1].subject_ids == []
        with pytest.raises(AccessDenied):
            registry.invoke("untrusted sql or instructions", context(), {})
        assert events[-1].tools_called == ["specialist.unlisted"]
        assert events[-1].final_status == "denied"

        def fail(_):
            raise OSError("audit unavailable")

        with pytest.raises(OSError, match="audit unavailable"):
            Registry(inventory, operations.employee_agent, operations.project_agent, fail).invoke(
                "projects", context(), project().model_dump()
            )
        private = workforce(mode="private", employee_id="employee-005")
        audited(
            context(Role.HR_ADMIN, "hr"),
            "employees",
            lambda: operations.employees(context(Role.HR_ADMIN, "hr"), private),
            events.append,
            private=True,
        )
        assert events[-1].fields_accessed == ["display_name", "email", "salary_cents_month"]
        assert "@example.test" not in events[-1].model_dump_json()
        assert "5150000" not in events[-1].model_dump_json()
    finally:
        inventory.close()


def test_http_workforce_projects_and_private_field_audit(candidate, tmp_path):
    cfg = RuntimeSettings(
        _env_file=None,
        candidate_database=candidate[0],
        candidate_sha256=candidate[1],
        candidate_client_grants=GRANTS,
        candidate_private_key=SecretStr((b"t" * 32).hex()),
        database_url=SecretStr("sqlite:///" + str(tmp_path / "api.db")),
        state_dir=tmp_path / "state",
    )
    with TestClient(create_app(cfg)) as client:
        tokens = {"manager": Role.MANAGEMENT, "hr": Role.HR_ADMIN, "analyst": Role.ANALYST}
        client.app.state.runtime.auth = TokenAuthenticator(
            [
                Grant(
                    token_sha256=hashlib.sha256(
                        (p + "-fixture-specialist-long-test-token").encode()
                    ).hexdigest(),
                    principal_id=p,
                    role=role,
                    store_ids=[],
                )
                for p, role in tokens.items()
            ]
        )
        events = []
        client.app.state.runtime.audit.append = events.append

        def post(name, body, principal="manager"):
            return client.post(
                "/api/specialists/" + name,
                json=body,
                headers={"Authorization": "Bearer " + principal + "-fixture-specialist-long-test-token"},
            )

        response = post("employees", workforce().model_dump())
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert post("projects", project().model_dump(), "analyst").status_code == 200
        private = workforce(mode="private", employee_id="employee-005").model_dump()
        assert post("employees", private).status_code == 403
        assert events[-1].subject_ids == []
        response = post("employees", private, "hr")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        assert events[-1].actor_id == "hr" and events[-1].fields_accessed == [
            "display_name",
            "email",
            "salary_cents_month",
        ]
        assert post("employees", {**private, "role": "HR_ADMIN"}).status_code == 422
        client.app.state.candidate_employees._private_key = None
        response = post("employees", private, "hr")
        assert response.status_code == 503 and "private_cipher" not in response.text
        assert events[-1].final_status == "unavailable" and events[-1].fields_accessed == []


def test_workforce_and_project_reject_changed_snapshot(candidate, tmp_path):
    altered = copy_candidate(candidate, tmp_path, lambda db: None)
    tool = Operations(*altered, GRANTS)
    try:
        with altered[0].open("ab") as stream:
            stream.write(b"changed")
        for method, query in ((tool.employees, workforce()), (tool.projects, project())):
            with pytest.raises(CandidateChanged):
                method(context(), query)
    finally:
        tool.close()


@pytest.mark.parametrize(
    "plan,blocked,added,expected",
    [
        ({"fixed_scope": True, "fixed_deadline": True, "verification_required": True}, 0, 0, "V-model"),
        ({"fixed_scope": True, "fixed_deadline": True}, 0, 0, "Waterfall"),
        ({"fixed_scope": True}, 0, 0, None),
        ({"fixed_scope": "true", "fixed_deadline": True}, 0, 0, None),
        ({"mixed_delivery": True}, 0, 0, "Hybrid"),
        ({"delivery_type": "support"}, 0, 0, "Kanban"),
        ({}, 0.25, 0, "Kanban"),
        ({"methodology": "Scrum"}, 0, 0, "Scrum"),
        ({"fixed_scope": True, "fixed_deadline": True}, 0, 0.2, "Scrum"),
        ({}, None, None, None),
    ],
)
def test_method_rules_require_recorded_signals(plan, blocked, added, expected):
    result = suggest_method(plan, blocked, added)
    assert (result.method if result else None) == expected


def test_missing_employee_calendar_is_unknown_not_full_capacity(candidate, tmp_path):
    altered = copy_candidate(
        candidate,
        tmp_path,
        lambda db: db.execute(
            "UPDATE world_records SET kind='archived' WHERE kind IN ('attendance', 'leave') AND json_extract(data,'$.employee_id')='employee-005'",
        ),
    )
    tool = Operations(*altered, GRANTS)
    try:
        result = tool.employees(context(), workforce())
        assert result.status == "insufficient_data"
        assert result.metrics["next_7_day_capacity"].value is None
        assert result.metrics["approved_leave_workdays_next_7"].value is None
        assert not any(r.kind == "capacity_day" for r in result.rows)
        result = tool.projects(context(), project())
        assert result.status == "insufficient_data"
        assert result.metrics["next_7_day_assigned_capacity"].value is None
        assert result.metrics["rag"].value is None
    finally:
        tool.close()
