"""Operator commands for account administration.

Run inside the app container, e.g.:
    docker compose exec app python -m backend.cli create-admin admin@example.com
Passwords are read from a hidden prompt (or --password-stdin) and never from argv.
"""
from __future__ import annotations

import argparse
import getpass
import re
import sqlite3
import sys

from backend.repositories import account_repository as accounts
from backend.services import quota_service

EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL.fullmatch(value):
        raise SystemExit("Invalid email address.")
    return value


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password (min 12 characters): ")
        if password != getpass.getpass("Repeat password: "):
            raise SystemExit("Passwords do not match.")
    if not 12 <= len(password) <= 256:
        raise SystemExit("Password must be 12-256 characters.")
    return password


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-admin", help="create a verified administrator account")
    create.add_argument("email")
    create.add_argument("--name", default="Administrator")
    create.add_argument("--password-stdin", action="store_true")
    for name, text in (("promote", "grant admin to an existing account"), ("demote", "remove admin from an account")):
        sub.add_parser(name, help=text).add_argument("email")
    sub.add_parser("list-admins", help="list administrator emails")
    sub.add_parser("quota-usage", help="today's Gemini usage per user")
    sub.add_parser("quota-status", help="show one user's allowance").add_argument("email")
    grant = sub.add_parser("quota-grant", help="add (or subtract, if negative) bonus Gemini requests for a user")
    grant.add_argument("email")
    grant.add_argument("units", type=int)
    limit = sub.add_parser("quota-limit", help="override a user's daily Gemini limit")
    limit.add_argument("email")
    limit.add_argument("limit", help="requests per day, or 'default' to use the fair share")
    args = parser.parse_args(argv)

    if args.command == "create-admin":
        email = _email(args.email)
        password = _read_password(args.password_stdin)
        try:
            accounts.register(email, args.name.strip() or "Administrator", password, email_verified=True, is_admin=True)
        except sqlite3.IntegrityError:
            raise SystemExit(f"{email} already exists. Use 'promote' instead.")
        print(f"Created administrator {email}.")
    elif args.command == "promote":
        email = _email(args.email)
        if not accounts.set_admin(email, True):
            raise SystemExit(f"No account for {email}.")
        print(f"{email} is now an administrator.")
    elif args.command == "demote":
        email = _email(args.email)
        admins = accounts.list_admins()
        if email in admins and len(admins) == 1:
            raise SystemExit("Refusing to remove the last administrator.")
        if not accounts.set_admin(email, False):
            raise SystemExit(f"No account for {email}.")
        print(f"{email} is no longer an administrator.")
    elif args.command == "list-admins":
        print("\n".join(accounts.list_admins()) or "(no administrators)")
    elif args.command == "quota-usage":
        rows = quota_service.usage_today()
        print(f"fair share {quota_service.fair_share()}/day, project pool {quota_service.pool_cap()}/day")
        print("\n".join(f"{r['email']}: {r['used']} used, {r['bonus_used']} from bonus" for r in rows) or "(no usage today)")
    else:
        account = accounts.account_by_email(_email(args.email))
        if account is None:
            raise SystemExit(f"No account for {args.email}.")
        if args.command == "quota-status":
            print(quota_service.status(account["id"]))
        elif args.command == "quota-grant":
            print(f"{args.email} bonus balance: {quota_service.grant_bonus(account['id'], args.units)}")
        else:
            value = None if args.limit == "default" else int(args.limit)
            if value is not None and value < 0:
                raise SystemExit("Limit must be 0 or more, or 'default'.")
            quota_service.set_daily_limit(account["id"], value)
            print(f"{args.email} daily limit: {'fair share' if value is None else value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
