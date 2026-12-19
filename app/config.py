"""Application Configuration & Startup Security Validator."""
import os
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from dotenv import load_dotenv
from app.logger import get_logger

load_dotenv()

_log = get_logger("config")

FORBIDDEN_JWT_SECRETS = {
    "",
    "carbon-tracker-dev-secret-change-me",
    "change_this_to_a_random_secret_string",
    "secret",
    "changeme",
    "your-secret-key",
}
FORBIDDEN_WEAK_PASSWORDS = {
    "123456",
    "12345678",
    "password",
    "password123",
    "admin",
    "admin123",
    "qwerty",
}

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or "").strip() or None
GEMINI_DATA_SHARING_ENABLED = os.getenv("GEMINI_DATA_SHARING_ENABLED", "true").strip().lower() in {
    "1", "true", "yes", "on"
}
GEMINI_TIMEOUT_SECONDS = max(3, min(60, int(os.getenv("GEMINI_TIMEOUT_SECONDS", "15"))))

PRIMARY_DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip() or None
TEST_DATABASE_URL = (os.getenv("TEST_DATABASE_URL") or "").strip() or None


def derive_test_database_url(primary_url: str | None) -> str | None:
    if TEST_DATABASE_URL:
        return TEST_DATABASE_URL
    if not primary_url:
        return None
    parsed = urlparse(primary_url)
    dbname = (parsed.path or "").lstrip("/") or "carbon_tracker"
    if not dbname.endswith("_test"):
        dbname = f"{dbname}_test"
    return urlunparse(parsed._replace(path=f"/{dbname}"))


def is_testing_mode() -> bool:
    return os.getenv("CARBON_TRACKER_TESTING", "").strip().lower() in {"1", "true", "yes"} or (
        "PYTEST_CURRENT_TEST" in os.environ
    )


DATABASE_URL = derive_test_database_url(PRIMARY_DATABASE_URL) if is_testing_mode() else PRIMARY_DATABASE_URL

# No hardcoded fallback secret: deployments MUST set a strong JWT_SECRET (>= 32 chars)
JWT_SECRET = (os.getenv("JWT_SECRET") or "").strip()
SESSION_ENCRYPTION_SECRET = (os.getenv("SESSION_ENCRYPTION_SECRET") or "").strip() or JWT_SECRET

JWT_EXPIRE_MINUTES = max(5, int(os.getenv("JWT_EXPIRE_MINUTES", "30")))
REFRESH_TOKEN_EXPIRE_HOURS = max(1, int(os.getenv("REFRESH_TOKEN_EXPIRE_HOURS", "8")))

API_BASE_URL = (os.getenv("API_BASE_URL") or "http://127.0.0.1:8000").strip().rstrip("/")

# Optional one-time initial Admin bootstrap from environment (never hardcoded)
ADMIN_EMAIL = (os.getenv("ADMIN_EMAIL") or "").strip().lower() or None
ADMIN_INITIAL_PASSWORD = os.getenv("ADMIN_INITIAL_PASSWORD") or None

# Email verification & optional SMTP delivery settings
REQUIRE_EMAIL_VERIFICATION = os.getenv("REQUIRE_EMAIL_VERIFICATION", "true").strip().lower() in {
    "1", "true", "yes", "on"
}
SMTP_HOST = (os.getenv("SMTP_HOST") or "").strip() or None
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = (os.getenv("SMTP_USER") or "").strip() or None
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or None
SMTP_FROM = (os.getenv("SMTP_FROM") or SMTP_USER or "noreply@frugalscientific.local").strip()

# Upload & archive safety limits
MAX_FILE_SIZE_MB = int(os.getenv("MAX_FILE_SIZE_MB", "10"))
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024
MAX_UNCOMPRESSED_ZIP_MB = int(os.getenv("MAX_UNCOMPRESSED_ZIP_MB", "50"))
MAX_UNCOMPRESSED_ZIP_BYTES = MAX_UNCOMPRESSED_ZIP_MB * 1024 * 1024
MAX_ZIP_COMPRESSION_RATIO = float(os.getenv("MAX_ZIP_COMPRESSION_RATIO", "100.0"))
MAX_ZIP_ENTRIES = int(os.getenv("MAX_ZIP_ENTRIES", "2000"))

# Rate limit thresholds & reverse-proxy trust
LOGIN_RATE_LIMIT_MAX_FAILURES = int(os.getenv("LOGIN_RATE_LIMIT_MAX_FAILURES", "5"))
LOGIN_RATE_LIMIT_WINDOW_MINUTES = int(os.getenv("LOGIN_RATE_LIMIT_WINDOW_MINUTES", "15"))
SIGNUP_RATE_LIMIT_MAX_ATTEMPTS = int(os.getenv("SIGNUP_RATE_LIMIT_MAX_ATTEMPTS", "5"))
SIGNUP_RATE_LIMIT_WINDOW_MINUTES = int(os.getenv("SIGNUP_RATE_LIMIT_WINDOW_MINUTES", "60"))
TRUST_PROXY_HEADERS = os.getenv("TRUST_PROXY_HEADERS", "false").strip().lower() in {"1", "true", "yes", "on"}


def validate_startup_config(active_db_url: str | None = None) -> None:
    """Fail fast at startup if critical security or operational settings are missing or unsafe."""
    db_url = active_db_url or (
        derive_test_database_url(PRIMARY_DATABASE_URL) if is_testing_mode() else PRIMARY_DATABASE_URL
    )
    if not db_url:
        raise RuntimeError(
            "Startup configuration error: DATABASE_URL is not set. Configure DATABASE_URL in .env."
        )

    parsed_db = urlparse(db_url)
    db_user = (parsed_db.username or "").strip().lower()
    if db_user in {"postgres", "rds_superuser", "admin", "root"}:
        msg = (
            f"DATABASE_URL connects as superuser/admin role '{db_user}'. "
            "Use a least-privilege application role (e.g., 'carbon_app') instead."
        )
        if APP_ENV == "production":
            raise RuntimeError(f"Startup security error: {msg}")
        _log.warning("SECURITY WARNING: %s", msg)

    if not JWT_SECRET or JWT_SECRET in FORBIDDEN_JWT_SECRETS or len(JWT_SECRET) < 32:
        raise RuntimeError(
            "Startup security error: JWT_SECRET must be set to a strong random secret (>= 32 characters) "
            "and cannot use a default placeholder value."
        )

    if GEMINI_DATA_SHARING_ENABLED:
        if not GEMINI_API_KEY or GEMINI_API_KEY == "your_gemini_api_key_here":
            raise RuntimeError(
                "Startup configuration error: GEMINI_API_KEY is missing or set to placeholder while "
                "GEMINI_DATA_SHARING_ENABLED=true. Set GEMINI_API_KEY or set GEMINI_DATA_SHARING_ENABLED=false."
            )

    if ADMIN_EMAIL or ADMIN_INITIAL_PASSWORD:
        if not (ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD):
            raise RuntimeError(
                "Startup configuration error: Both ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD must be set together."
            )
        if len(ADMIN_INITIAL_PASSWORD) < 12 or ADMIN_INITIAL_PASSWORD.lower() in FORBIDDEN_WEAK_PASSWORDS:
            raise RuntimeError(
                "Startup security error: ADMIN_INITIAL_PASSWORD must be at least 12 characters and not a weak password."
            )

    model_path = Path(__file__).resolve().parent / "ml" / "scope3_model.joblib"
    if not model_path.exists():
        raise RuntimeError(f"Startup configuration error: Trained ML bundle missing at {model_path}.")
