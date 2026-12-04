from __future__ import annotations

import argparse
import getpass
import re

from backend.core.security import hash_password
from persistence.postgres_storage import InvalidTransitionError, PostgresStorage
from persistence.session import build_engine_from_environment, build_session_factory


def valid_email(value: str) -> str:
    normalized = value.strip().lower()
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", normalized) is None:
        raise argparse.ArgumentTypeError("Enter a valid owner email address.")
    return normalized


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision the single authorized VoltCare owner account."
    )
    parser.add_argument("--email", required=True, type=valid_email)
    args = parser.parse_args()

    password = getpass.getpass("Owner password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm owner password: ")
    if len(password) < 12:
        parser.error("Owner password must be at least 12 characters.")
    if password != confirmation:
        parser.error("Passwords do not match.")

    engine = build_engine_from_environment()
    try:
        storage = PostgresStorage(build_session_factory(engine))
        storage.provision_owner_account(args.email, hash_password(password))
    except InvalidTransitionError as exc:
        parser.error(str(exc))
    finally:
        engine.dispose()
    print("Authorized owner account provisioned.")


if __name__ == "__main__":
    main()
