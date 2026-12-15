"""PostgreSQL Connection, Auto-Database Provisioning, and SQLAlchemy 2.0 Session Factory."""
from urllib.parse import urlparse, urlunparse
import psycopg2
from psycopg2 import sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import DATABASE_URL

_engine = None
_SessionLocal = None
_db_ensured = False


def _normalize_sqlalchemy_url(db_url: str) -> str:
    if db_url.startswith("postgres://"):
        return db_url.replace("postgres://", "postgresql+psycopg2://", 1)
    if db_url.startswith("postgresql://"):
        return db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return db_url


def ensure_database_exists():
    """On a fresh clone, automatically create the target PostgreSQL database if it does not exist yet."""
    global _db_ensured
    if _db_ensured:
        return
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL is not set in .env")

    try:
        conn = psycopg2.connect(DATABASE_URL)
        conn.close()
        _db_ensured = True
        return
    except psycopg2.OperationalError as err:
        if "does not exist" not in str(err).lower():
            raise

    parsed = urlparse(DATABASE_URL)
    target_db = (parsed.path or "").lstrip("/")
    if not target_db:
        raise ValueError("DATABASE_URL is missing a database name.")

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    admin_conn = psycopg2.connect(admin_url)
    admin_conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (target_db,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db)))
        _db_ensured = True
    finally:
        admin_conn.close()


def get_engine():
    """Return a singleton SQLAlchemy 2.0 Engine bound to DATABASE_URL."""
    global _engine
    if _engine is None:
        if not DATABASE_URL:
            raise ValueError("DATABASE_URL is not set in .env")
        ensure_database_exists()
        _engine = create_engine(_normalize_sqlalchemy_url(DATABASE_URL), pool_pre_ping=True)
    return _engine


def get_session_factory():
    """Return the SQLAlchemy SessionLocal factory."""
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=get_engine())
    return _SessionLocal


def get_db():
    """FastAPI dependency yielding a managed SQLAlchemy ORM Session."""
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_connection():
    """Create and return a new PostgreSQL DBAPI connection (auto-creating the database if needed)."""
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL is not set in .env")
    ensure_database_exists()
    return psycopg2.connect(DATABASE_URL)


def test_connection():
    """Verify the PostgreSQL connection and list existing tables."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;"
            )
            tables = [row[0] for row in cur.fetchall()]
        return tables
    finally:
        conn.close()
