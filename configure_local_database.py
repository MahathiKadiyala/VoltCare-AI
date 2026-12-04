from __future__ import annotations

import ipaddress
import os
import re
import shutil
import sys
from datetime import datetime
from getpass import getpass
from pathlib import Path
from urllib.parse import quote, urlsplit


PROJECT_ROOT = Path(__file__).resolve().parent
ENV_PATH = PROJECT_ROOT / ".env"
DATABASE_NAME = "voltcare_stage2"
DATABASE_USER = "postgres"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5432

ASSIGNMENT_PATTERN = re.compile(
    r"^\s*(?:export\s+)?(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=(?P<value>.*)$"
)
DATABASE_LINE_PATTERN = re.compile(
    r"^(?P<prefix>\s*(?:export\s+)?DATABASE_URL\s*=\s*).*$"
)


def parse_assignment(line: str) -> tuple[str, str] | None:
    content = line.rstrip("\r\n")
    match = ASSIGNMENT_PATTERN.match(content)
    if match is None:
        return None
    return match.group("key"), match.group("value")


def value_is_nonempty(value: str) -> bool:
    stripped = value.strip()
    if stripped.startswith(("'", '"')):
        quote_mark = stripped[0]
        closing_quote = stripped.find(quote_mark, 1)
        if closing_quote >= 0:
            return bool(stripped[1:closing_quote].strip())
    else:
        stripped = re.split(r"\s+#", stripped, maxsplit=1)[0].strip()
    return bool(stripped)


def setting_is_nonempty(text: str, key: str) -> bool:
    last_value: str | None = None
    for line in text.splitlines():
        assignment = parse_assignment(line)
        if assignment is not None and assignment[0] == key:
            last_value = assignment[1]
    return last_value is not None and value_is_nonempty(last_value)


def preferred_line_ending(text: str) -> str:
    match = re.search(r"\r\n|\n|\r", text)
    return match.group(0) if match else os.linesep


def upsert_database_url(text: str, connection_url: str) -> str:
    line_ending = preferred_line_ending(text)
    lines = text.splitlines(keepends=True)
    updated_lines: list[str] = []
    found = False

    for line in lines:
        content = line.rstrip("\r\n")
        ending = line[len(content):]
        match = DATABASE_LINE_PATTERN.match(content)
        if match is None:
            updated_lines.append(line)
            continue
        updated_lines.append(f"{match.group('prefix')}{connection_url}{ending}")
        found = True

    if found:
        return "".join(updated_lines)

    if text and not text.endswith(("\n", "\r")):
        updated_lines.append(line_ending)
    updated_lines.append(f"DATABASE_URL={connection_url}{line_ending}")
    return "".join(updated_lines)


def normalize_host(host: str) -> tuple[str, str]:
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host or any(char.isspace() or char in "/@?#" for char in host):
        raise ValueError("Enter a host name or IP address only.")

    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError as exc:
            raise ValueError("Enter a valid IPv6 address.") from exc
        return host, f"[{host}]"

    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", host):
        raise ValueError("Enter a valid host name or IPv4 address.")
    return host, host


def make_connection_url(password: str, host: str, port: int) -> str:
    normalized_host, authority_host = normalize_host(host)
    encoded_password = quote(password, safe="")
    connection_url = (
        f"postgresql+psycopg://{DATABASE_USER}:{encoded_password}"
        f"@{authority_host}:{port}/{DATABASE_NAME}"
    )
    parsed = urlsplit(connection_url)
    if (
        parsed.scheme != "postgresql+psycopg"
        or parsed.username != DATABASE_USER
        or parsed.hostname != normalized_host
        or parsed.port != port
        or parsed.path != f"/{DATABASE_NAME}"
    ):
        raise ValueError("The generated database URL did not pass local validation.")
    return connection_url


def create_backup() -> Path:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup_path = ENV_PATH.with_name(f".env.backup-{timestamp}")
    shutil.copy2(ENV_PATH, backup_path)
    return backup_path


def write_existing_file(data: bytes) -> None:
    with ENV_PATH.open("r+b") as env_file:
        env_file.seek(0)
        env_file.write(data)
        env_file.truncate()
        env_file.flush()
        os.fsync(env_file.fileno())


def main() -> int:
    if not ENV_PATH.is_file():
        print("The existing .env file was not found; no file was created.")
        return 1

    try:
        original_bytes = ENV_PATH.read_bytes()
        has_utf8_bom = original_bytes.startswith(b"\xef\xbb\xbf")
        original_text = original_bytes.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        print("Could not safely read the existing .env file; no changes were made.")
        return 1

    if not setting_is_nonempty(original_text, "GROQ_API_KEY"):
        print("A non-empty GROQ_API_KEY was not found; no changes were made.")
        return 1

    try:
        password = getpass("PostgreSQL password: ")
        if not password:
            print("A non-empty password is required; no changes were made.")
            return 1

        host_input = input(f"PostgreSQL host [{DEFAULT_HOST}]: ").strip()
        host = host_input or DEFAULT_HOST
        port_input = input(f"PostgreSQL port [{DEFAULT_PORT}]: ").strip()
        port = int(port_input) if port_input else DEFAULT_PORT
        if not 1 <= port <= 65535:
            raise ValueError("Port must be between 1 and 65535.")

        connection_url = make_connection_url(password, host, port)
        del password
        updated_text = upsert_database_url(original_text, connection_url)
        del connection_url
        updated_bytes = (
            (("\ufeff" if has_utf8_bom else "") + updated_text).encode("utf-8")
        )
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration cancelled; no changes were made.")
        return 1
    except (ValueError, OSError):
        print("Input or local file validation failed; no changes were made.")
        return 1

    try:
        backup_path = create_backup()
    except OSError:
        print("Could not back up .env; no changes were made.")
        return 1

    try:
        write_existing_file(updated_bytes)
        written_text = ENV_PATH.read_bytes().decode("utf-8-sig")
        database_url_present = setting_is_nonempty(written_text, "DATABASE_URL")
        groq_key_present = setting_is_nonempty(written_text, "GROQ_API_KEY")
        if not database_url_present or not groq_key_present:
            raise OSError("Post-write configuration validation failed.")
    except (OSError, UnicodeDecodeError):
        try:
            shutil.copy2(backup_path, ENV_PATH)
        except OSError:
            print("Validation failed; automatic restoration also failed. Keep the backup.")
            return 1
        print("Validation failed; the original .env was restored from its backup.")
        return 1

    print("DATABASE_URL is configured: yes.")
    print("GROQ_API_KEY remains present: yes.")
    print("A timestamped .env backup was created.")
    print("No database connection was tested.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
