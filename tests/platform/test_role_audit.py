"""Read-only counts and private assignment checks on disposable account fixtures."""

import json
import secrets
import sqlite3
from contextlib import closing

import pytest

from app.api.schemas import Role
from app.auth.crypto import Secrets
from app.auth.role_audit import audit_roles, main
from app.local_workspace import create_accounts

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
    assert "workspace_assignments_verified" not in report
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


@pytest.fixture(scope="module")
def provisioned_snapshot(tmp_path_factory):
    key = secrets.token_bytes(32)
    database = tmp_path_factory.mktemp("synthetic") / "auth.db"
    create_accounts(database, key)
    return database.read_bytes(), key


@pytest.fixture
def workspace(tmp_path, provisioned_snapshot):
    snapshot, key = provisioned_snapshot
    database = tmp_path / "private-marker.db"
    key_file = tmp_path / "private-marker.key"
    database.write_bytes(snapshot)
    key_file.write_text(key.hex(), encoding="ascii")
    return database, key_file


def test_workspace_verifies_private_bindings_and_reports_only_counts(workspace, capsys):
    database, key_file = workspace
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE auth_accounts SET status='active' WHERE role='MANAGEMENT'")
    before = {file: file.read_bytes() for file in database.parent.iterdir()}
    assert main([str(database), "--workspace-key", str(key_file)]) == 0
    captured = capsys.readouterr()
    assert not captured.err
    assert json.loads(captured.out) == {
        "workspace_assignments_verified": True,
        "total": 4,
        "by_target": {"Admin": 1, "HR": 1, "Manager": 1, "Viewer": 1},
        "groups": [
            {"role": "ADMIN", "target_role": "Admin", "status": "pending", "count": 1},
            {"role": "ANALYST", "target_role": "Viewer", "status": "pending", "count": 1},
            {"role": "HR_ADMIN", "target_role": "HR", "status": "pending", "count": 1},
            {"role": "MANAGEMENT", "target_role": "Manager", "status": "active", "count": 1},
        ],
    }
    assert {file: file.read_bytes() for file in database.parent.iterdir()} == before


def assert_rejected(workspace, capsys, *options):
    database, key_file = workspace
    before = database.read_bytes()
    assert main([str(database), "--workspace-key", str(key_file), *options]) == 1
    captured = capsys.readouterr()
    assert not captured.out and captured.err
    assert "private-marker" not in captured.err and "reviewer" not in captured.err
    assert key_file.read_text() not in captured.err
    assert database.read_bytes() == before


def test_template_requires_exact_account_set_and_explicit_legacy_option(workspace, capsys):
    database, key_file = workspace
    assert main([str(database), "--legacy-three-account"]) == 1
    assert "--workspace-key" in capsys.readouterr().err
    assert_rejected(workspace, capsys, "--legacy-three-account")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM auth_accounts WHERE role='ANALYST'")
    assert_rejected(workspace, capsys)
    report = audit_roles(database, workspace_key=key_file, legacy_three_account=True)
    assert report["total"] == 3 and report["workspace_assignments_verified"]
    assert report["by_target"]["Viewer"] == 0
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM auth_accounts WHERE role='HR_ADMIN'")
    assert_rejected(workspace, capsys, "--legacy-three-account")


def test_swapped_grants_fail_even_with_unchanged_counts(workspace, capsys):
    database, _ = workspace
    initial = audit_roles(database)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "UPDATE auth_accounts SET role=CASE role WHEN 'ADMIN' THEN 'MANAGEMENT' "
            "WHEN 'MANAGEMENT' THEN 'ADMIN' ELSE role END"
        )
    assert audit_roles(database) == initial
    assert_rejected(workspace, capsys)


def test_validly_encrypted_wrong_principal_fails(workspace, capsys):
    database, key_file = workspace
    crypto = Secrets(bytes.fromhex(key_file.read_text()))
    with closing(sqlite3.connect(database)) as db, db:
        identity = db.execute("SELECT id FROM auth_accounts WHERE role='ADMIN'").fetchone()[0]
        db.execute(
            "UPDATE auth_accounts SET principal_cipher=? WHERE id=?",
            (crypto.seal(identity, "principal", "reviewer"), identity),
        )
    assert_rejected(workspace, capsys)


@pytest.mark.parametrize(
    "change",
    [
        "role='TEAM_LEAD'",
        "role='private-marker'",
        "status='invited'",
        "status='disabled'",
        "email_lookup='private-marker'",
        "principal_cipher='private-marker'",
        "store_ids='private-marker'",
        """store_ids='["location-2"]'""",
        """store_ids='["location-2","location-3","location-4"]'""",
        """store_ids='["location-2","location-3","location-3"]'""",
    ],
)
def test_keyed_audit_fails_closed_on_assignment_drift(workspace, capsys, change):
    database, _ = workspace
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(f"UPDATE auth_accounts SET {change} WHERE role='MANAGEMENT'")
    assert_rejected(workspace, capsys)


@pytest.mark.parametrize("replacement", ["private-marker", "01" * 32])
def test_invalid_or_wrong_key_never_falls_back_to_counts(workspace, capsys, replacement):
    _, key_file = workspace
    key_file.write_text(replacement)
    assert_rejected(workspace, capsys)


def test_workspace_audit_uses_checkpoint_guard(workspace, capsys):
    database, _ = workspace
    database.with_name(database.name + "-wal").touch()
    assert_rejected(workspace, capsys)
