"""Local operator provisioning; never accepts passwords on the command line."""

import argparse
import getpass
import os

from app.api.schemas import RequestContext, Role
from app.auth.credentials import Credentials
from app.services.database_service import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("--role", choices=[r.value for r in Role], required=True)
    parser.add_argument("--store", action="append", default=[])
    args = parser.parse_args()
    database = None
    try:
        database = Database(os.environ["RETAILOPS_AUTH_DATABASE_URL"], schema_mode="migrated")
        credentials = Credentials(database, bytes.fromhex(os.environ["RETAILOPS_AUTH_KEY"]))
        password = getpass.getpass("New password (15–128 characters): ")
        if password != getpass.getpass("Confirm password: "):
            raise ValueError("Mismatch")
        credentials.provision(
            RequestContext(principal_id="local-operator", session_id="provision", role=Role.ADMIN),
            email=args.email,
            password=password,
            principal_id=args.email,
            role=Role(args.role),
            store_ids=args.store,
        )
        print("Account provisioned. First sign-in requires authenticator enrollment.")
    except Exception:
        parser.exit(1, "Provisioning failed. Check the migrated database, key, account and password.\n")
    finally:
        if database is not None:
            database.close()


if __name__ == "__main__":
    main()
