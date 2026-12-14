import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
import jwt
import psycopg2
from app.config import JWT_SECRET, JWT_EXPIRE_MINUTES
from app.database import get_connection


def create_access_token(user: dict) -> str:
    """Create a signed JWT token that expires in 30 minutes."""
    payload = {
        "user_id": user["user_id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "department": user.get("department"),
        "role": user.get("role", "employee"),
        "exp": datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def verify_access_token(token: str):
    """Verify a JWT token. Returns user dict if valid, or None if expired/invalid."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        return {
            "user_id": payload["user_id"],
            "full_name": payload["full_name"],
            "email": payload["email"],
            "department": payload.get("department"),
            "role": payload.get("role", "employee"),
        }
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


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


def register_user(full_name: str, email: str, password: str, department: str = None, role: str = "employee"):
    """Validate inputs, block duplicate Gmail accounts, and create a new employee user in PostgreSQL."""
    full_name = full_name.strip()
    email = email.strip().lower()
    role = role.strip().lower() if role else "employee"
    if role not in {"employee", "user"}:
        return False, "Public sign-up only supports the 'employee' role."

    if len(full_name) < 2:
        return False, "Please enter your full name (at least 2 characters)."

    if not re.match(r"^[a-z0-9._%+-]+@gmail\.com$", email):
        return False, "Please enter a valid Gmail address ending with @gmail.com."

    if len(password) < 6:
        return False, "Password must be at least 6 characters long."

    password_hash = _hash_password(password)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Explicit duplicate check before inserting
            cur.execute("SELECT 1 FROM users WHERE email = %s;", (email,))
            if cur.fetchone():
                return False, "An account with this Gmail already exists. Please log in instead."

            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department, role)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING user_id, full_name, email, department, role;
                """,
                (full_name, email, password_hash, department.strip() if department else None, role),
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
        return False, "An account with this Gmail already exists. Please log in instead."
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


def authenticate_admin(email: str, password: str):
    """Verify admin credentials against PostgreSQL (only role='admin' allowed)."""
    ok, result = authenticate_user(email, password)
    if not ok:
        return False, result
    if result.get("role") != "admin":
        return False, "Access denied: this account does not have admin privileges."
    return True, result


def ensure_default_admin():
    """Ensure the default admin account (xyz@gmail.com / 123456) exists without overwriting future password changes."""
    pw_hash = _hash_password("123456")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department, role)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (email) DO NOTHING;
                """,
                ("Admin", "xyz@gmail.com", pw_hash, "Administration", "admin"),
            )
        conn.commit()
    finally:
        conn.close()


def _ensure_sessions_table(cur):
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS user_sessions (
            session_id TEXT PRIMARY KEY,
            jwt_token TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
    )


def create_session(user: dict) -> str:
    """Create a 30-min signed JWT stored server-side and return an opaque session handle for URL persistence."""
    token = create_access_token(user)
    session_id = secrets.token_urlsafe(24)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _ensure_sessions_table(cur)
            cur.execute("DELETE FROM user_sessions WHERE created_at < NOW() - INTERVAL '2 hours';")
            cur.execute(
                "INSERT INTO user_sessions (session_id, jwt_token) VALUES (%s, %s);",
                (session_id, token),
            )
        conn.commit()
        return session_id
    finally:
        conn.close()


def verify_session(session_id: str):
    """Resolve an opaque session handle to its server-side JWT and enforce 30-minute JWT expiry."""
    if not session_id:
        return None
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _ensure_sessions_table(cur)
            cur.execute("SELECT jwt_token FROM user_sessions WHERE session_id = %s;", (session_id,))
            row = cur.fetchone()
            if not row:
                conn.commit()
                return None
            user = verify_access_token(row[0])
            if user is None:
                cur.execute("DELETE FROM user_sessions WHERE session_id = %s;", (session_id,))
            conn.commit()
            return user
    finally:
        conn.close()


def revoke_session(session_id: str):
    """Invalidate an opaque session handle on Sign Out."""
    if not session_id:
        return
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            _ensure_sessions_table(cur)
            cur.execute("DELETE FROM user_sessions WHERE session_id = %s;", (session_id,))
        conn.commit()
    finally:
        conn.close()
