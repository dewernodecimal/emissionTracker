import hashlib
import secrets
import psycopg2
from app.database import get_connection


def _hash_password(password: str, salt: str = None) -> str:
    """Hash a password with a random salt using PBKDF2-HMAC-SHA256."""
    if salt is None:
        salt = secrets.token_hex(16)
    pw_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000).hex()
    return f"{salt}${pw_hash}"


def _verify_password(password: str, stored_hash: str) -> bool:
    """Check if a plain-text password matches the stored salt$hash."""
    try:
        salt, _ = stored_hash.split("$", 1)
        return secrets.compare_digest(_hash_password(password, salt), stored_hash)
    except ValueError:
        return False


def register_user(full_name: str, email: str, password: str, department: str = None):
    """Create a new user in PostgreSQL. Returns (True, user_dict) or (False, error_msg)."""
    email = email.strip().lower()
    if not full_name.strip() or not email or not password:
        return False, "Full name, email, and password are required."

    password_hash = _hash_password(password)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department)
                VALUES (%s, %s, %s, %s)
                RETURNING user_id, full_name, email, department, role;
                """,
                (full_name.strip(), email, password_hash, department.strip() if department else None),
            )
            row = cur.fetchone()
        conn.commit()
        return True, {
            "user_id": row[0],
            "full_name": row[1],
            "email": row[2],
            "department": row[3],
            "role": row[4],
        }
    except psycopg2.IntegrityError:
        conn.rollback()
        return False, "An account with this email already exists."
    finally:
        conn.close()


def authenticate_user(email: str, password: str):
    """Verify email and password against PostgreSQL. Returns (True, user_dict) or (False, error_msg)."""
    email = email.strip().lower()
    if not email or not password:
        return False, "Email and password are required."

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, full_name, email, password_hash, department, role
                FROM users
                WHERE email = %s;
                """,
                (email,),
            )
            row = cur.fetchone()

        if not row or not _verify_password(password, row[3]):
            return False, "Invalid email or password."

        return True, {
            "user_id": row[0],
            "full_name": row[1],
            "email": row[2],
            "department": row[4],
            "role": row[5],
        }
    finally:
        conn.close()
