"""Explicit migration CLI; secrets and database exceptions stay out of output."""

import argparse
import os
import sys

from app.db.migrate import check, sql, upgrade


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("upgrade", "check", "sql"))
    args = parser.parse_args()
    url = os.environ.get("RETAILOPS_DATABASE_URL", "")
    if not url:
        print("Set RETAILOPS_DATABASE_URL explicitly; no default database is selected.", file=sys.stderr)
        return 2
    try:
        if args.action == "sql":
            print(sql(url))
        else:
            {"upgrade": upgrade, "check": check}[args.action](url)
            print("Database schema is current.")
    except Exception:
        print(
            "Schema operation failed. Check the configured driver, connectivity, revision and schema; "
            "use a new isolated database for the initial migration. Connection details suppressed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
