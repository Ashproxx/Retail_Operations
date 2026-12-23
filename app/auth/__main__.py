"""Local operator account provisioning and one-time code issuance."""

import argparse
import getpass
import os
import sys

from app.api.schemas import RequestContext, Role
from app.auth.credentials import HANDOFF_SECONDS, Credentials
from app.auth.roles import resolve_role
from app.services.database_service import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("--action", choices=["provision", "invite", "reinvite", "reset"], default="provision")
    parser.add_argument(
        "--role",
        type=resolve_role,
        help="Admin, HR (global HR_ADMIN), Manager, Viewer or an exact grant such as scoped HR_USER.",
    )
    parser.add_argument("--store", action="append", default=[])
    args = parser.parse_args()
    if args.action in {"provision", "invite"}:
        if args.role is None:
            parser.error("New accounts require --role.")
    elif args.role is not None or args.store:
        parser.error("Existing account codes cannot change grants.")
    if args.action != "provision" and not sys.stdout.isatty():
        parser.error("Display a one-time code only in a private interactive terminal.")
    operator = RequestContext(principal_id="local-operator", session_id=args.action, role=Role.ADMIN)
    database = None
    try:
        database = Database(os.environ["RETAILOPS_AUTH_DATABASE_URL"], schema_mode="migrated")
        credentials = Credentials(database, bytes.fromhex(os.environ["RETAILOPS_AUTH_KEY"]))
        if args.action in {"reset", "reinvite"}:
            proof = credentials.issue_handoff(
                operator, email=args.email, purpose="reset" if args.action == "reset" else "invite"
            )
        elif args.action == "invite":
            proof = credentials.invite(
                operator, email=args.email, principal_id=args.email, role=args.role, store_ids=args.store
            )
        else:
            password = getpass.getpass("New password (15–128 characters): ")
            if password != getpass.getpass("Confirm password: "):
                raise ValueError("Mismatch")
            credentials.provision(
                operator,
                email=args.email,
                password=password,
                principal_id=args.email,
                role=args.role,
                store_ids=args.store,
            )
            print("Account provisioned. First sign-in requires authenticator enrollment.")
            return
        print(
            f"Give this code privately to the verified account owner. Valid for {HANDOFF_SECONDS // 60} minutes."
        )
        print(proof.token.get_secret_value())
    except Exception:
        parser.exit(1, "Account action failed. Check the migrated database, key and account state.\n")
    finally:
        if database is not None:
            database.close()


if __name__ == "__main__":
    main()
