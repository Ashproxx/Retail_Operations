"""Count trusted grants and their workspace labels in an offline SQLite auth database."""

import argparse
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


class RoleAuditError(Exception):
    """Safe to display without revealing database values."""


def audit_roles(database: Path) -> dict:
    """Keep scoped grants distinct even when they share a display label."""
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
    except (OSError, sqlite3.Error):
        raise RoleAuditError("Cannot read account role counts from the SQLite database.") from None
    return {"total": sum(totals.values()), "by_target": totals, "groups": groups}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, help="Closed SQLite auth database")
    args = parser.parse_args(argv)
    try:
        report = audit_roles(args.database)
    except RoleAuditError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
