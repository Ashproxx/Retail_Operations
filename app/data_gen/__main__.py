"""Seed or verify an isolated synthetic candidate; no network or existing-data reads."""

import argparse
import json
import os
from datetime import date
from pathlib import Path

from app.data_gen.generate import Config
from app.data_gen.seed import seed, validate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["seed", "validate"])
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--as-of", type=date.fromisoformat)
    parser.add_argument("--months", type=int, default=18)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--operations-evidence", action="store_true")
    args = parser.parse_args()
    if args.command == "seed" and args.as_of is None:
        parser.error("seed requires an explicit --as-of YYYY-MM-DD for reproducibility")
    try:
        key = bytes.fromhex(os.environ["RETAILOPS_WORLD_KEY"])
        report = (
            seed(args.database, Config(args.as_of, args.seed, args.months, args.operations_evidence), key)
            if args.command == "seed"
            else validate(args.database, key)
        )
    except Exception:
        parser.exit(
            1,
            "Candidate operation failed. Check the key, options and path; existing databases are never overwritten.\n",
        )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
