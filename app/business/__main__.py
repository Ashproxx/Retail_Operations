"""Explicit planning database migration and consistent backup; never run on startup."""
import argparse
from pathlib import Path
from app.business.store import migrate, backup, connect


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['migrate', 'backup', 'check'])
    parser.add_argument('--database', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.command == 'migrate':
        migrate(args.database)
        print('Planning schema version 2 ready. No records seeded.')
    elif args.command == 'backup':
        if not args.output:
            parser.error('--output is required')
        backup(args.database, args.output)
        print('Consistent backup created.')
    else:
        with connect(args.database) as db:
            print('Integrity:', db.execute('PRAGMA integrity_check').fetchone()[0])
            print('Foreign-key violations:', len(db.execute('PRAGMA foreign_key_check').fetchall()))
            print('Records:', db.execute('SELECT COUNT(*) FROM business_records').fetchone()[0])


if __name__ == '__main__':
    main()
