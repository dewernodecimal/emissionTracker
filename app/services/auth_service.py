"""Authentication, Bcrypt Password Hashing, Encrypted Refresh Sessions, Rate Limiting & Email Verification."""
import base64
import hashlib
import json
import re
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import bcrypt
import jwt
import psycopg2
from cryptography.fernet import Fernet, InvalidToken

from app.config import (
    APP_ENV,
    FORBIDDEN_WEAK_PASSWORDS,
    JWT_EXPIRE_MINUTES,
    JWT_SECRET,
    LOGIN_RATE_LIMIT_MAX_FAILURES,
    LOGIN_RATE_LIMIT_WINDOW_MINUTES,
    REFRESH_TOKEN_EXPIRE_HOURS,
    REQUIRE_EMAIL_VERIFICATION,
    SESSION_ENCRYPTION_SECRET,
    SIGNUP_RATE_LIMIT_MAX_ATTEMPTS,
    SIGNUP_RATE_LIMIT_WINDOW_MINUTES,
    SMTP_FROM,
    SMTP_HOST,
    SMTP_PASSWORD,
    SMTP_PORT,
    SMTP_USER,
)
from app.database import get_connection
from app.logger import get_logger, increment_metric

_log = get_logger("auth")
BCRYPT_ROUNDS = 12
VERIFICATION_CODE_EXPIRE_MINUTES = 15
MAX_VERIFICATION_ATTEMPTS = 5
_fernet_instance: Fernet | None = None


def _get_session_fernet() -> Fernet:
    """Derive a 32-byte Fernet encryption key (AES-128-CBC + HMAC-SHA256) from SESSION_ENCRYPTION_SECRET."""
    global _fernet_instance
    if _fernet_instance is None:
        secret = SESSION_ENCRYPTION_SECRET or JWT_SECRET
        if not secret or len(secret) < 32:
            raise RuntimeError("SESSION_ENCRYPTION_SECRET / JWT_SECRET must be at least 32 characters.")
        key_bytes = hashlib.pbkdf2_hmac(
            "sha256",
            secret.encode("utf-8"),
            b"carbon-tracker-session-encryption-v2",
            200_000,
            dklen=32,
        )
        _fernet_instance = Fernet(base64.urlsafe_b64encode(key_bytes))
    return _fernet_instance


def _sha256_hex(raw_value: str) -> str:
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


# ── Password Hashing (Bcrypt cost=12 + transparent upgrade from legacy PBKDF2) ──
def _hash_password(password: str) -> str:
    """Hash a password using bcrypt (work factor 12)."""
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS))
    return hashed.decode("utf-8")


def _is_bcrypt_hash(stored_hash: str) -> bool:
    return stored_hash.startswith(("$2b$", "$2a$", "$2y$"))


def _verify_password(password: str, stored_hash: str) -> tuple[bool, bool]:
    """Verify password against stored hash.
    Returns (is_valid, needs_rehash_to_bcrypt).
    """
    if not stored_hash:
        return False, False
    try:
        if _is_bcrypt_hash(stored_hash):
            ok = bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("utf-8"))
            return ok, False
        # Legacy PBKDF2 salt$hex fallback (automatically upgraded to bcrypt upon successful login)
        if "$" in stored_hash:
            salt, _ = stored_hash.split("$", 1)
            legacy_hex = hashlib.pbkdf2_hmac(
                "sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000
            ).hex()
            ok = secrets.compare_digest(f"{salt}${legacy_hex}", stored_hash)
            return ok, ok
    except (ValueError, TypeError):
        return False, False
    return False, False


def purge_weak_default_admin() -> None:
    """Remove any leftover legacy hardcoded 'xyz@gmail.com' account if its password is still '123456'."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, password_hash FROM users WHERE email = 'xyz@gmail.com';")
            row = cur.fetchone()
            if row:
                matches_weak, _ = _verify_password("123456", row[1])
                if matches_weak:
                    cur.execute("DELETE FROM users WHERE user_id = %s;", (row[0],))
                    conn.commit()
                    _log.warning("Purged insecure legacy default account xyz@gmail.com (weak password '123456').")
    except Exception:
        _log.exception("Failed checking/purging legacy weak default admin account")
    finally:
        conn.close()


# ── Sliding-Window Rate Limiting (Login & Signup) ──
def is_rate_limited(identifier: str, action: str, max_events: int, window_minutes: int) -> bool:
    """Return True if identifier exceeded max_events within window_minutes."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM auth_rate_limits WHERE created_at < NOW() - INTERVAL '24 hours';"
            )
            cur.execute(
                """
                SELECT COUNT(*)
                FROM auth_rate_limits
                WHERE identifier = %s
                  AND action = %s
                  AND created_at >= NOW() - (%s * INTERVAL '1 minute');
                """,
                (identifier, action, int(window_minutes)),
            )
            cnt = int(cur.fetchone()[0])
        conn.commit()
        if cnt >= max_events:
            increment_metric("rate_limit_blocks_total")
            return True
        return False
    finally:
        conn.close()


def record_rate_limit_event(identifier: str, action: str) -> None:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO auth_rate_limits (identifier, action) VALUES (%s, %s);",
                (identifier, action),
            )
        conn.commit()
    finally:
        conn.close()


def check_login_rate_limit(email: str, client_ip: str) -> tuple[bool, str | None]:
    norm_email = (email or "").strip().lower()
    if client_ip and is_rate_limited(
        f"ip:{client_ip}", "login_fail", LOGIN_RATE_LIMIT_MAX_FAILURES * 10, LOGIN_RATE_LIMIT_WINDOW_MINUTES
    ):
        return False, f"Too many failed login attempts from your IP. Try again in {LOGIN_RATE_LIMIT_WINDOW_MINUTES} minutes."
    if norm_email and is_rate_limited(
        f"email:{norm_email}", "login_fail", LOGIN_RATE_LIMIT_MAX_FAILURES, LOGIN_RATE_LIMIT_WINDOW_MINUTES
    ):
        return False, f"Too many failed login attempts for this account. Try again in {LOGIN_RATE_LIMIT_WINDOW_MINUTES} minutes."
    return True, None


def record_failed_login(email: str, client_ip: str) -> None:
    norm_email = (email or "").strip().lower()
    if client_ip:
        record_rate_limit_event(f"ip:{client_ip}", "login_fail")
    if norm_email:
        record_rate_limit_event(f"email:{norm_email}", "login_fail")


def check_signup_rate_limit(client_ip: str) -> tuple[bool, str | None]:
    key = f"ip:{client_ip or 'unknown'}"
    if is_rate_limited(key, "signup", SIGNUP_RATE_LIMIT_MAX_ATTEMPTS, SIGNUP_RATE_LIMIT_WINDOW_MINUTES):
        return False, f"Too many account creation attempts. Please wait {SIGNUP_RATE_LIMIT_WINDOW_MINUTES} minutes."
    return True, None


def record_signup_attempt(client_ip: str) -> None:
    record_rate_limit_event(f"ip:{client_ip or 'unknown'}", "signup")


# ── JWT Access Tokens & Encrypted Refresh Sessions ──
def create_access_token(user: dict) -> str:
    """Create a short-lived signed HS256 JWT access token (default 30 minutes)."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["user_id"]),
        "jti": secrets.token_hex(16),
        "iat": now,
        "exp": now + timedelta(minutes=JWT_EXPIRE_MINUTES),
        "user_id": user["user_id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "department": user.get("department"),
        "role": user.get("role", "employee"),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def revoke_access_token(token: str) -> bool:
    """Blacklist a JWT's jti on logout so it cannot be reused before expiry."""
    if not token:
        return False
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"], options={"verify_exp": False})
    except jwt.InvalidTokenError:
        return False
    jti = payload.get("jti")
    if not jti:
        return False
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM revoked_tokens WHERE revoked_at < NOW() - INTERVAL '4 hours';")
            cur.execute(
                "INSERT INTO revoked_tokens (jti) VALUES (%s) ON CONFLICT (jti) DO NOTHING;",
                (jti,),
            )
        conn.commit()
        return True
    finally:
        conn.close()


def verify_access_token(token: str) -> dict | None:
    """Verify JWT signature, expiry, revocation blacklist, email_verified status, and DB user record."""
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=["HS256"],
            options={"require": ["exp", "user_id", "email"]},
        )
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None

    jti = payload.get("jti")
    user_id = payload.get("user_id")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if jti:
                cur.execute("SELECT 1 FROM revoked_tokens WHERE jti = %s;", (jti,))
                if cur.fetchone():
                    return None
            cur.execute(
                "SELECT user_id, full_name, email, department, role, email_verified FROM users WHERE user_id = %s;",
                (user_id,),
            )
            row = cur.fetchone()
            if not row:
                return None
            if REQUIRE_EMAIL_VERIFICATION and not bool(row[5]):
                return None
        exp_ts = payload.get("exp")
        return {
            "user_id": row[0],
            "full_name": row[1],
            "email": row[2],
            "department": row[3],
            "role": row[4],
            "email_verified": bool(row[5]),
            "jti": jti,
            "exp": int(exp_ts) if exp_ts is not None else None,
        }
    finally:
        conn.close()


def create_refresh_session(user: dict) -> str:
    """Issue a high-entropy refresh token, storing ONLY its SHA-256 hash + Fernet-encrypted metadata in DB."""
    raw_refresh = secrets.token_urlsafe(36)
    session_hash = _sha256_hex(raw_refresh)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=REFRESH_TOKEN_EXPIRE_HOURS)
    expires_naive = expires_at.replace(tzinfo=None)

    session_meta = {
        "user_id": int(user["user_id"]),
        "email": str(user["email"]),
        "issued_at": int(datetime.now(timezone.utc).timestamp()),
        "nonce": secrets.token_hex(8),
    }
    encrypted_blob = _get_session_fernet().encrypt(json.dumps(session_meta).encode("utf-8")).decode("utf-8")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE expires_at IS NOT NULL AND expires_at < NOW();")
            cur.execute(
                """
                INSERT INTO user_sessions (session_id, user_id, encrypted_token, expires_at)
                VALUES (%s, %s, %s, %s);
                """,
                (session_hash, int(user["user_id"]), encrypted_blob, expires_naive),
            )
        conn.commit()
        return raw_refresh
    finally:
        conn.close()


def rotate_refresh_session(raw_refresh_token: str) -> tuple[bool, dict | str]:
    """Validate & consume an existing refresh token, returning a fresh (access_token, refresh_token, user)."""
    if not raw_refresh_token or len(raw_refresh_token) < 16:
        return False, "Invalid refresh token."

    session_hash = _sha256_hex(raw_refresh_token)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM user_sessions
                WHERE session_id = %s
                RETURNING user_id, encrypted_token, expires_at;
                """,
                (session_hash,),
            )
            row = cur.fetchone()
            if not row:
                conn.commit()
                return False, "Refresh session expired or already used. Please sign in again."

            db_user_id, encrypted_blob, expires_at = row
            if expires_at is not None and expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
                conn.commit()
                return False, "Refresh session expired. Please sign in again."

            try:
                decrypted = json.loads(
                    _get_session_fernet().decrypt(encrypted_blob.encode("utf-8")).decode("utf-8")
                )
            except (InvalidToken, ValueError, TypeError, AttributeError):
                conn.commit()
                return False, "Corrupted or invalid session cipher. Please sign in again."

            if int(decrypted.get("user_id", -1)) != int(db_user_id):
                conn.commit()
                return False, "Session identity mismatch."

            cur.execute(
                "SELECT user_id, full_name, email, department, role, email_verified FROM users WHERE user_id = %s;",
                (db_user_id,),
            )
            u_row = cur.fetchone()
            conn.commit()

        if not u_row or (REQUIRE_EMAIL_VERIFICATION and not bool(u_row[5])):
            return False, "Account not found or not verified."

        user_dict = {
            "user_id": u_row[0],
            "full_name": u_row[1],
            "email": u_row[2],
            "department": u_row[3],
            "role": u_row[4],
            "email_verified": bool(u_row[5]),
        }
        new_access = create_access_token(user_dict)
        new_refresh = create_refresh_session(user_dict)
        return True, {
            "access_token": new_access,
            "refresh_token": new_refresh,
            "user": user_dict,
        }
    finally:
        conn.close()


def revoke_refresh_session(raw_refresh_token: str | None) -> None:
    """Delete a refresh session by its SHA-256 hash on Sign Out."""
    if not raw_refresh_token:
        return
    session_hash = _sha256_hex(raw_refresh_token)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM user_sessions WHERE session_id = %s;", (session_hash,))
        conn.commit()
    finally:
        conn.close()


# ── Email Verification Delivery & Validation ──
def _deliver_verification_code(email: str, full_name: str, code: str) -> bool:
    """Send 6-digit verification code via SMTP STARTTLS when configured."""
    if not SMTP_HOST:
        _log.info(
            "SMTP_HOST not configured (APP_ENV=%s); generated verification OTP for %s.",
            APP_ENV, email,
        )
        return False

    msg = EmailMessage()
    msg["Subject"] = "Verify your FrugalScientific Scope 3 ESG Platform account"
    msg["From"] = SMTP_FROM
    msg["To"] = email
    msg.set_content(
        f"Hello {full_name},\n\n"
        f"Your 6-digit email verification code is: {code}\n\n"
        f"This code expires in {VERIFICATION_CODE_EXPIRE_MINUTES} minutes.\n"
    )
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.ehlo()
            if SMTP_PORT in (587, 25):
                server.starttls()
            if SMTP_USER and SMTP_PASSWORD:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        _log.exception("Failed sending SMTP verification email to %s", email)
        return False


def issue_email_verification_code(user_id: int, email: str, full_name: str) -> tuple[str, bool]:
    """Generate a 6-digit OTP, store its SHA-256 hash in DB, and attempt SMTP delivery."""
    code = f"{secrets.randbelow(900_000) + 100_000:06d}"
    code_hash = _sha256_hex(f"{email.lower()}:{code}")
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=VERIFICATION_CODE_EXPIRE_MINUTES)).replace(tzinfo=None)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE email_verification_tokens SET consumed = TRUE WHERE user_id = %s AND consumed = FALSE;",
                (user_id,),
            )
            cur.execute(
                """
                INSERT INTO email_verification_tokens (user_id, email, code_hash, expires_at)
                VALUES (%s, %s, %s, %s);
                """,
                (user_id, email.lower(), code_hash, expires_at),
            )
        conn.commit()
    finally:
        conn.close()

    sent_via_smtp = _deliver_verification_code(email, full_name, code)
    return code, sent_via_smtp


def verify_email_code(email: str, code: str) -> tuple[bool, dict | str]:
    """Validate a 6-digit signup verification code and mark the user account email_verified=True."""
    norm_email = (email or "").strip().lower()
    clean_code = (code or "").strip()
    if not norm_email or not re.match(r"^\d{6}$", clean_code):
        return False, "Please enter a valid 6-digit verification code."

    expected_hash = _sha256_hex(f"{norm_email}:{clean_code}")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT token_id, user_id, code_hash, attempts, expires_at
                FROM email_verification_tokens
                WHERE email = %s AND consumed = FALSE
                ORDER BY created_at DESC
                LIMIT 1;
                """,
                (norm_email,),
            )
            tok = cur.fetchone()
            if not tok:
                return False, "No active verification code found. Please request a new code."

            token_id, user_id, stored_hash, attempts, expires_at = tok
            if expires_at < datetime.now(timezone.utc).replace(tzinfo=None):
                cur.execute("UPDATE email_verification_tokens SET consumed = TRUE WHERE token_id = %s;", (token_id,))
                conn.commit()
                return False, "Verification code expired. Please request a new code."

            if attempts >= MAX_VERIFICATION_ATTEMPTS:
                cur.execute("UPDATE email_verification_tokens SET consumed = TRUE WHERE token_id = %s;", (token_id,))
                conn.commit()
                return False, "Maximum verification attempts exceeded. Please request a new code."

            if not secrets.compare_digest(expected_hash, stored_hash):
                cur.execute(
                    "UPDATE email_verification_tokens SET attempts = attempts + 1 WHERE token_id = %s;",
                    (token_id,),
                )
                conn.commit()
                return False, "Incorrect verification code."

            cur.execute("UPDATE email_verification_tokens SET consumed = TRUE WHERE token_id = %s;", (token_id,))
            cur.execute(
                """
                UPDATE users
                SET email_verified = TRUE
                WHERE user_id = %s
                RETURNING user_id, full_name, email, department, role, email_verified;
                """,
                (user_id,),
            )
            u_row = cur.fetchone()
        conn.commit()

        if not u_row:
            return False, "User account not found."
        return True, {
            "user_id": u_row[0],
            "full_name": u_row[1],
            "email": u_row[2],
            "department": u_row[3],
            "role": u_row[4],
            "email_verified": bool(u_row[5]),
        }
    finally:
        conn.close()


def resend_verification_code(email: str) -> tuple[bool, dict | str]:
    norm_email = (email or "").strip().lower()
    if not norm_email:
        return False, "Email address is required."
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, full_name, email_verified FROM users WHERE email = %s;",
                (norm_email,),
            )
            row = cur.fetchone()
    finally:
        conn.close()

    if not row:
        return False, "No pending account found for that email."
    if bool(row[2]):
        return False, "This email address is already verified. Please log in."
    code, sent_smtp = issue_email_verification_code(row[0], norm_email, row[1])
    return True, {"code": code, "sent_via_smtp": sent_smtp}


# ── Account Registration & Authentication ──
def register_user(
    full_name: str,
    email: str,
    password: str,
    department: str = None,
    role: str = "employee",
    auto_verify: bool = False,
):
    """Validate inputs, enforce strong password + unique email, and create user with bcrypt hash."""
    full_name = (full_name or "").strip()
    email = (email or "").strip().lower()
    role = (role or "employee").strip().lower()
    if role not in {"employee", "user"}:
        return False, "Public sign-up only supports the 'employee' role."

    if len(full_name) < 2:
        return False, "Please enter your full name (at least 2 characters)."

    if not re.match(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", email):
        return False, "Please enter a valid work or personal email address."

    if len(password or "") < 8 or (password or "").lower() in FORBIDDEN_WEAK_PASSWORDS:
        return False, "Password must be at least 8 characters long and not a common weak password."

    verified_initial = True if (auto_verify or not REQUIRE_EMAIL_VERIFICATION) else False
    password_hash = _hash_password(password)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM users WHERE email = %s;", (email,))
            if cur.fetchone():
                return False, "An account with this Gmail already exists. Please log in instead."

            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department, role, email_verified)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING user_id, full_name, email, department, role, email_verified;
                """,
                (full_name, email, password_hash, department.strip() if department else None, role, verified_initial),
            )
            row = cur.fetchone()
        conn.commit()
        user_dict = {
            "user_id": row[0],
            "full_name": row[1],
            "email": row[2],
            "department": row[3],
            "role": row[4],
            "email_verified": bool(row[5]),
        }
        if not verified_initial:
            code, sent_smtp = issue_email_verification_code(row[0], email, full_name)
            user_dict["_verification_code"] = code
            user_dict["_sent_via_smtp"] = sent_smtp
        return True, user_dict
    except psycopg2.IntegrityError:
        conn.rollback()
        return False, "An account with this Gmail already exists. Please log in instead."
    finally:
        conn.close()


def authenticate_user(email: str, password: str):
    """Verify email, bcrypt password (with transparent legacy rehash), and email_verified status."""
    email = (email or "").strip().lower()
    if not email or not password:
        return False, "Email and password are required."

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, full_name, email, password_hash, department, role, email_verified
                FROM users
                WHERE email = %s;
                """,
                (email,),
            )
            row = cur.fetchone()

            if not row:
                # Constant-time dummy bcrypt check to prevent user-enumeration timing leaks
                bcrypt.checkpw(b"dummy-password", b"$2b$12$KIXQ1vW0fF7.9l0r7qY6yO8zM0yR4B6.wA5dD3cE2fG1hI0jK9lM.")
                return False, "Invalid email or password."

            is_valid, needs_rehash = _verify_password(password, row[3])
            if not is_valid:
                return False, "Invalid email or password."

            if needs_rehash:
                upgraded_hash = _hash_password(password)
                cur.execute(
                    "UPDATE users SET password_hash = %s WHERE user_id = %s;",
                    (upgraded_hash, row[0]),
                )
                conn.commit()
                _log.info("Upgraded legacy PBKDF2 password hash to bcrypt for user_id=%s.", row[0])

        if REQUIRE_EMAIL_VERIFICATION and not bool(row[6]):
            return False, "Email verification required. Please enter the 6-digit verification code sent to your email."

        return True, {
            "user_id": row[0],
            "full_name": row[1],
            "email": row[2],
            "department": row[4],
            "role": row[5],
            "email_verified": bool(row[6]),
        }
    finally:
        conn.close()
