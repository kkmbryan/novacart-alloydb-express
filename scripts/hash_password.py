#!/usr/bin/env python3
"""Zero-dependency scrypt password hash CLI for novacart-alloydb-express app_login mode.

Generates and verifies scrypt password hashes matching the Node.js frontend
`crypto.scrypt` format:

    scrypt$16384$8$1$<base64(16-byte salt)>$<base64(64-byte derived key)>

Usage examples:
    # Interactive (prompts for username + confirmed hidden password):
    python3 scripts/hash_password.py

    # Pipe JSON directly into Google Cloud Secret Manager:
    python3 scripts/hash_password.py --user demo-user | \\
      gcloud secrets versions add novacart-express-app-auth-users \\
        --project=<YOUR_GCP_PROJECT_ID> --data-file=-

    # Append or update a user in an existing JSON credential file:
    python3 scripts/hash_password.py --user analyst --append-file users.json > users.updated.json

    # Non-interactive (for CI / automated testing):
    printf 'MyStrongPass123!\\n' | python3 scripts/hash_password.py --user demo-user --stdin-password

    # Verify a password against an existing hash:
    python3 scripts/hash_password.py --verify 'scrypt$16384$8$1$...'
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import secrets
import sys
from pathlib import Path
from typing import Any

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SCRYPT_SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
SECRET_NAME = "novacart-express-app-auth-users"


def hash_password(password: str) -> str:
    """Derive a salted scrypt hash compatible with Node.js crypto.scrypt."""
    if not password:
        raise ValueError("Password must not be empty.")
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    digest_b64 = base64.b64encode(digest).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${digest_b64}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a plaintext password against a scrypt$N$r$p$salt$digest string in constant time."""
    parts = encoded_hash.strip().split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        if n <= 1 or (n & (n - 1)) != 0 or r <= 0 or p <= 0:
            return False
        salt = base64.b64decode(parts[4], validate=True)
        expected = base64.b64decode(parts[5], validate=True)
        if not salt or not expected:
            return False
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            maxmem=SCRYPT_MAXMEM,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


def _read_stdin_password() -> str:
    raw = sys.stdin.readline()
    return raw.rstrip("\r\n")


def _prompt_username() -> str:
    sys.stderr.write("Username: ")
    sys.stderr.flush()
    line = sys.stdin.readline()
    username = line.strip()
    if not username:
        raise ValueError("Username must not be empty.")
    return username


def _prompt_password_confirmed(username: str) -> str:
    pw1 = getpass.getpass(f"Password for '{username}': ", stream=sys.stderr)
    if not pw1:
        raise ValueError("Password must not be empty.")
    pw2 = getpass.getpass(f"Confirm password for '{username}': ", stream=sys.stderr)
    if not hmac.compare_digest(pw1.encode("utf-8"), pw2.encode("utf-8")):
        raise ValueError("Passwords do not match.")
    if len(pw1) < 12:
        print(
            "WARNING: Password is shorter than 12 characters; use a strong passphrase for shared environments.",
            file=sys.stderr,
        )
    return pw1


def _load_existing_users(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array in {path}, got {type(data).__name__}.")
    for idx, entry in enumerate(data):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("username"), str)
            or not isinstance(entry.get("password_hash"), str)
        ):
            raise ValueError(
                f"Invalid entry at index {idx} in {path}: expected {{\"username\": str, \"password_hash\": str}}."
            )
    return data


def _upsert_user(users: list[dict[str, Any]], username: str, password_hash: str) -> None:
    for entry in users:
        if entry["username"] == username:
            entry["password_hash"] = password_hash
            return
    users.append({"username": username, "password_hash": password_hash})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate or verify scrypt password hashes for novacart-alloydb-express app_login mode "
            f"(Secret Manager secret: {SECRET_NAME})."
        )
    )
    parser.add_argument(
        "-u",
        "--user",
        action="append",
        dest="users",
        metavar="USERNAME",
        help="Username to hash (may be specified multiple times in interactive mode).",
    )
    parser.add_argument(
        "--stdin-password",
        action="store_true",
        help="Read password from stdin without confirmation prompt (for non-interactive automation/tests).",
    )
    parser.add_argument(
        "--append-file",
        type=Path,
        metavar="PATH",
        help="Existing JSON user array file to merge/upsert into (outputs updated JSON to stdout).",
    )
    parser.add_argument(
        "--verify",
        metavar="SCRYPT_HASH",
        help="Verify a password against an existing scrypt$16384$8$1$... hash (exits 0 on match, 1 otherwise).",
    )
    parser.add_argument(
        "--project",
        default="<YOUR_GCP_PROJECT_ID>",
        help="GCP project ID to display in the sample gcloud command (stderr only).",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="Suppress helper gcloud instructions on stderr (stdout is always pure JSON).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.verify:
        password = (
            _read_stdin_password()
            if args.stdin_password
            else getpass.getpass("Password to verify: ", stream=sys.stderr)
        )
        matched = verify_password(password, args.verify)
        print("MATCH" if matched else "MISMATCH", file=sys.stderr)
        return 0 if matched else 1

    usernames: list[str] = [u.strip() for u in (args.users or []) if u.strip()]
    if args.stdin_password and len(usernames) != 1:
        parser.error("--stdin-password requires exactly one --user USERNAME.")

    if not usernames:
        try:
            usernames = [_prompt_username()]
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    try:
        entries = _load_existing_users(args.append_file) if args.append_file else []
        for username in usernames:
            password = (
                _read_stdin_password()
                if args.stdin_password
                else _prompt_password_confirmed(username)
            )
            encoded = hash_password(password)
            _upsert_user(entries, username, encoded)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    json_payload = json.dumps(entries, indent=2, ensure_ascii=False)
    print(json_payload)

    if not args.json_only:
        print("", file=sys.stderr)
        print(
            f"# Upload this JSON array to Secret Manager ({SECRET_NAME}):",
            file=sys.stderr,
        )
        print(
            f"gcloud secrets versions add {SECRET_NAME} \\\n"
            f"  --project={args.project} \\\n"
            f"  --data-file=- <<'EOF'\n"
            f"{json_payload}\n"
            f"EOF",
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
