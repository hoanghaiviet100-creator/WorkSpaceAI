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
    else:
        print("\n".join(accounts.list_admins()) or "(no administrators)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
