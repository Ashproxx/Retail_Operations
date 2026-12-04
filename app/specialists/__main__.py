"""Explicit local candidate-document indexing and dedicated inbox operations."""

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["index-documents", "init-inbox", "check-inbox", "backup-inbox"])
    parser.add_argument("--database", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--inbox", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    from app.business.store import backup
    from app.specialists.clients import Clients
    from app.specialists.inbox import Inbox, initialize

    tool = None
    try:
        if args.command == "init-inbox":
            if args.inbox is None:
                raise ValueError
            initialize(args.inbox)
            report = {"initialized": True, "records_seeded": 0, "delivery": "not_sent"}
        else:
            if not args.database or not args.sha256:
                raise ValueError
            tool = Clients(args.database, args.sha256, {})
            if args.command == "index-documents":
                if not args.directory:
                    raise ValueError
                report = {
                    "chunks_indexed": tool.index_documents(args.directory),
                    "source": "SYNTHETIC",
                    "embedding": "local lexical baseline",
                }
            else:
                if not args.inbox:
                    raise ValueError
                inbox = Inbox(args.inbox, tool, lambda _: None)
                report = inbox.verify()
                if args.command == "backup-inbox":
                    if not args.destination:
                        raise ValueError
                    backup(args.inbox, args.destination)
                    report["backup_verified"] = Inbox(args.destination, tool, lambda _: None).verify()[
                        "valid"
                    ]
    except Exception:
        parser.exit(
            1,
            "Specialist setup failed; check explicit paths, snapshot hash and initialized inbox. Existing databases are never overwritten.\n",
        )
    finally:
        if tool is not None:
            tool.close()
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
