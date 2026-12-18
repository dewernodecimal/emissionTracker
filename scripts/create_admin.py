"""Secure Administrator Account Provisioning CLI (No Hardcoded Credentials).

Usage:
    python -m scripts.create_admin --email admin@gmail.com --name "Platform Admin"
"""
import argparse
import getpass
import sys
from app.config import FORBIDDEN_WEAK_PASSWORDS
from app.init_db import init_database
from app.database import get_connection
from app.services.auth_service import _hash_password


def main():
    parser = argparse.ArgumentParser(description="Create or promote a Scope 3 Platform Administrator.")
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--name", default="Administrator", help="Full name")
    parser.add_argument("--password", default=None, help="Password (>= 12 chars; prompted securely if omitted)")
    args = parser.parse_args()

    email = args.email.strip().lower()
    pw = args.password or getpass.getpass("Enter administrator password (>= 12 chars): ")
    if len(pw) < 12 or pw.lower() in FORBIDDEN_WEAK_PASSWORDS:
        print("Error: Administrator password must be at least 12 characters and not a weak password.", file=sys.stderr)
        sys.exit(1)

    init_database()
    pw_hash = _hash_password(pw)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department, role, email_verified)
                VALUES (%s, %s, %s, 'Administration', 'admin', TRUE)
                ON CONFLICT (email) DO UPDATE
                    SET password_hash = EXCLUDED.password_hash,
                        role = 'admin',
                        email_verified = TRUE
                RETURNING user_id;
                """,
                (args.name.strip(), email, pw_hash),
            )
            uid = cur.fetchone()[0]
        conn.commit()
        print(f"Administrator account ready (user_id={uid}, email={email}).")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
