"""Local operator account provisioning and one-time code issuance."""

import argparse
import getpass
import os
import sys
import warnings

from app.api.schemas import RequestContext, Role
from app.auth.credentials import HANDOFF_SECONDS, LOCAL_OPERATOR, Credentials
from app.auth.roles import resolve_role
from app.services.database_service import Database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "email", nargs="?", help="Omit for reenroll. Reinvite also supports a private prompt."
    )
    parser.add_argument(
        "--action",
        choices=["provision", "invite", "reinvite", "reset", "reenroll"],
        default="provision",
        help="Use reenroll only after independent owner verification when both MFA methods are lost.",
    )
    parser.add_argument(
        "--role",
        type=resolve_role,
        help="Admin, HR (global HR_ADMIN), Manager, Viewer or an exact grant such as scoped HR_USER.",
    )
    parser.add_argument("--store", action="append", default=[])
    args = parser.parse_args()
    verify_owner = args.action in {"reenroll", "reinvite"}
    if args.action == "reenroll" and args.email is not None:
        parser.error("Enter the account email only at the private prompt for reenrollment.")
    if not verify_owner and not args.email:
        parser.error("An account email is required.")
    if args.action in {"provision", "invite"}:
        if args.role is None:
            parser.error("New accounts require --role.")
    elif args.role is not None or args.store:
        parser.error("Existing account codes cannot change grants.")
    if (args.action != "provision" and not sys.stdout.isatty()) or (verify_owner and not sys.stdin.isatty()):
        parser.error("Display a one-time code only in a private interactive terminal.")
    operator = RequestContext(principal_id=LOCAL_OPERATOR, session_id=args.action, role=Role.ADMIN)
    database = None
    try:
        if verify_owner:
            if args.email is None:
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    args.email = getpass.getpass("Account email (hidden): ")
            if args.action == "reenroll":
                print("This revokes all sessions, the password, authenticator and recovery codes.")
            if input("Type VERIFIED only after independently verifying the account owner: ") != "VERIFIED":
                parser.error("Independent identity verification is required.")
        database = Database(os.environ["RETAILOPS_AUTH_DATABASE_URL"], schema_mode="migrated")
        credentials = Credentials(database, bytes.fromhex(os.environ["RETAILOPS_AUTH_KEY"]))
        if args.action == "reset" or verify_owner:
            proof = credentials.issue_handoff(
                operator,
                email=args.email,
                purpose="invite" if args.action == "reinvite" else args.action,
                identity_verified=verify_owner,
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
    except getpass.GetPassWarning:
        parser.exit(1, "Account action cancelled. Use a private terminal that can hide input.\n")
    except Exception:
        parser.exit(1, "Account action failed. Check the migrated database, key and account state.\n")
    finally:
        if database is not None:
            database.close()


if __name__ == "__main__":
    main()
