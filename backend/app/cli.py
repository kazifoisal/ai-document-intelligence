"""Command-line utilities: ``python -m app.cli create-user --username alice``."""

from __future__ import annotations

import argparse
import getpass
import sys

from app.core.config import get_settings
from app.db.session import create_db_engine, create_session_factory
from app.repositories import users as user_repo
from app.security.passwords import hash_password


def _create_user(username: str, password_stdin: bool) -> int:
    settings = get_settings()
    if password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Repeat password: "):
            print("passwords do not match", file=sys.stderr)
            return 2
    if len(password) < settings.auth_min_password_length:
        print(
            f"password must be at least {settings.auth_min_password_length} characters",
            file=sys.stderr,
        )
        return 2
    factory = create_session_factory(create_db_engine(settings))
    with factory() as session, session.begin():
        if user_repo.get_user_by_username(session, username):
            print(f"user {username!r} already exists", file=sys.stderr)
            return 1
        user = user_repo.create_user(
            session, username, hash_password(password, settings.bcrypt_rounds)
        )
        print(f"created user {user.username} ({user.id})")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-user", help="create an API user")
    create.add_argument("--username", required=True)
    create.add_argument("--password-stdin", action="store_true", help="read password from stdin")
    args = parser.parse_args(argv)
    if args.command == "create-user":
        return _create_user(args.username, args.password_stdin)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
