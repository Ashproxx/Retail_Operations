"""Count offline SQLite grants and optionally verify the local demo workspace assignments."""

import argparse
import hmac
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from app.api.schemas import Role
from app.auth.roles import TargetRole, target_role

_COUNTS = """
    SELECT role, status, COUNT(*)
    FROM auth_accounts
    GROUP BY role COLLATE BINARY, status COLLATE BINARY
    ORDER BY role, status
"""
_ASSIGNMENTS = """
    SELECT id, email_lookup, principal_cipher, role, store_ids, status
    FROM auth_accounts
"""


class RoleAuditError(Exception):
    """Safe to display without revealing database values."""


def _verify_workspace(
    db: sqlite3.Connection, key_file: Path, legacy_three_account: bool, require_enrolled: bool
) -> None:
    # Keep the default count-only command independent of the demo and auth dependencies.
    from app.auth.crypto import Secrets, email_key
    from app.local_workspace import ACCOUNTS

    try:
        secrets = Secrets(bytes.fromhex(key_file.read_text(encoding="ascii").strip()))
    except (OSError, ValueError):
        raise RoleAuditError("Cannot read a valid local workspace key.") from None

    # Credentials would start write transactions. Check the existing key binding read-only.
    binding = db.execute("SELECT key_check FROM auth_state WHERE id = 1").fetchone()
    if (
        not binding
        or not isinstance(binding[0], str)
        or not binding[0].isascii()
        or not hmac.compare_digest(binding[0], secrets.digest("key-binding", "credential-storage-v1"))
    ):
        raise RoleAuditError("Workspace key does not match the credential database.")

    expected = {
        secrets.digest("email", email_key(f"{principal}@example.test")): (principal, role.value)
        for principal, role in ACCOUNTS.items()
        if not (legacy_three_account and principal == "viewer")
    }
    mismatch = "Account assignments do not match the selected workspace template."
    if len(expected) != (3 if legacy_three_account else 4):
        raise RoleAuditError(mismatch)
    try:
        for account, lookup, cipher, grant, stores, status in db.execute(_ASSIGNMENTS):
            if (
                lookup not in expected
                or status not in {"pending", "active"}
                or not isinstance(account, str)
                or not isinstance(cipher, str)
                or not isinstance(stores, str)
                or json.loads(stores) != ["location-2", "location-3"]
                or (secrets.open(account, "principal", cipher), grant) != expected.pop(lookup)
            ):
                raise RoleAuditError(mismatch)
    except (ValueError, RecursionError):
        raise RoleAuditError(mismatch) from None
    if expected:
        raise RoleAuditError(mismatch)
    if require_enrolled:
        for account, status, cipher in db.execute("SELECT id, status, totp_cipher FROM auth_accounts"):
            if status != "active" or not isinstance(cipher, str):
                raise RoleAuditError("Workspace enrollment is incomplete.")
            try:
                if not secrets.open(account, "totp", cipher):
                    raise ValueError
            except ValueError:
                raise RoleAuditError("Cannot verify workspace enrollment.") from None


def audit_roles(
    database: Path,
    *,
    workspace_key: Path | None = None,
    legacy_three_account: bool = False,
    require_enrolled: bool = False,
) -> dict:
    """Keep scoped grants distinct even when they share a display label."""
    if legacy_three_account and workspace_key is None:
        raise RoleAuditError("--legacy-three-account requires --workspace-key.")
    if require_enrolled and workspace_key is None:
        raise RoleAuditError("--require-enrolled requires --workspace-key.")
    totals = {label.value: 0 for label in TargetRole}
    groups = []
    try:
        path = database.resolve(strict=True)
        # Immutable mode never creates SQLite sidecars and cannot recover an outstanding journal.
        if any(path.with_name(path.name + suffix).exists() for suffix in ("-wal", "-journal")):
            raise RoleAuditError("Use a closed, checkpointed SQLite database without a WAL or journal.")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            for grant, status, count in db.execute(_COUNTS):
                try:
                    role = Role(grant)
                    label = target_role(role).value
                except (ValueError, KeyError):
                    raise RoleAuditError("Unknown or unmapped account role.") from None
                if status not in {"invited", "pending", "active", "disabled"}:
                    raise RoleAuditError("Unknown account status.")
                totals[label] += count
                groups.append({"role": role.value, "target_role": label, "status": status, "count": count})
            if workspace_key is not None:
                _verify_workspace(db, workspace_key, legacy_three_account, require_enrolled)
    except (OSError, sqlite3.Error):
        raise RoleAuditError("Cannot read account role counts from the SQLite database.") from None
    report = {"total": sum(totals.values()), "by_target": totals, "groups": groups}
    if workspace_key is not None:
        report["workspace_assignments_verified"] = True
    if require_enrolled:
        report["workspace_enrollment_verified"] = True
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Closed SQLite auth database")
    parser.add_argument(
        "--workspace-key", type=Path, metavar="PATH", help="Verify all four demo assignments using auth.key"
    )
    parser.add_argument(
        "--legacy-three-account",
        action="store_true",
        help="With --workspace-key, require the original three demo accounts only",
    )
    parser.add_argument(
        "--require-enrolled",
        action="store_true",
        help="With --workspace-key, require active accounts and readable account-bound TOTP secrets.",
    )
    args = parser.parse_args(argv)
    try:
        report = audit_roles(
            args.database,
            workspace_key=args.workspace_key,
            legacy_three_account=args.legacy_three_account,
            require_enrolled=args.require_enrolled,
        )
    except RoleAuditError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
