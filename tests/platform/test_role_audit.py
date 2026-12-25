"""Read-only, aggregate-only inspection of disposable account fixtures."""

import json
import sqlite3
from contextlib import closing

import pytest

from app.api.schemas import Role
from app.auth.role_audit import audit_roles, main

EXPECTED = {
    "ADMIN": "Admin",
    "HR_ADMIN": "HR",
    "HR_USER": "HR",
    "MANAGEMENT": "Manager",
    "TEAM_LEAD": "Manager",
    "STORE_MANAGER": "Manager",
    "INVENTORY_MANAGER": "Manager",
    "ANALYST": "Viewer",
    "PRICING_ANALYST": "Viewer",
    "SUPPORT_AGENT": "Viewer",
    "EMPLOYEE": "Viewer",
}


def accounts(tmp_path, rows):
    database = tmp_path / "private-marker.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "CREATE TABLE auth_accounts (role TEXT COLLATE NOCASE, status TEXT, extra TEXT DEFAULT 'private-marker')"
        )
        db.executemany("INSERT INTO auth_accounts (role, status) VALUES (?, ?)", rows)
    return database


def test_exact_grants_and_statuses_remain_distinct(tmp_path, capsys):
    assert set(EXPECTED) == {role.value for role in Role}
    rows = [(grant, "active") for grant in EXPECTED]
    rows += [("HR_USER", status) for status in ("active", "disabled", "pending", "invited")]
    database = accounts(tmp_path, rows)
    before = database.read_bytes()
    assert main([str(database)]) == 0
    captured = capsys.readouterr()
    assert not captured.err and "private-marker" not in captured.out
    report = json.loads(captured.out)
    assert report["total"] == len(rows)
    assert report["by_target"] == {"Admin": 1, "HR": 6, "Manager": 4, "Viewer": 4}
    assert report["groups"] == [
        {"role": role, "target_role": EXPECTED[role], "status": status, "count": rows.count((role, status))}
        for role, status in sorted(set(rows))
    ]
    assert database.read_bytes() == before
    assert list(tmp_path.iterdir()) == [database]


def test_absent_labels_are_counted_without_provisioning(tmp_path):
    database = accounts(tmp_path, [("TEAM_LEAD", "active")])
    assert audit_roles(database)["by_target"] == {"Admin": 0, "HR": 0, "Manager": 1, "Viewer": 0}


@pytest.mark.parametrize(
    ("grant", "status", "message"),
    [
        ("private-marker", "active", "role"),
        ("HR", "active", "role"),
        ("hr_user", "active", "role"),
        (None, "disabled", "role"),
        ("HR_USER", "private-marker", "status"),
    ],
)
def test_unknown_values_fail_without_echoing_or_printing_partial_results(
    tmp_path, capsys, grant, status, message
):
    database = accounts(tmp_path, [("HR_USER", "active"), (grant, status)])
    assert main([str(database)]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert message in captured.err and "private-marker" not in captured.err


def test_missing_database_is_never_created(tmp_path, capsys):
    database = tmp_path / "private-marker.db"
    assert main([str(database)]) == 1
    assert not database.exists()
    assert "private-marker" not in capsys.readouterr().err


@pytest.mark.parametrize("suffix", ["-wal", "-journal"])
def test_uncheckpointed_snapshot_is_rejected(tmp_path, capsys, suffix):
    database = accounts(tmp_path, [("ADMIN", "active")])
    database.with_name(database.name + suffix).touch()
    assert main([str(database)]) == 1
    captured = capsys.readouterr()
    assert not captured.out and "checkpointed" in captured.err
