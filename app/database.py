"""PostgreSQL Connection Pooling, Test-DB Isolation, and SQLAlchemy 2.0 Session Factory."""
import os
import threading
from urllib.parse import urlparse, urlunparse
import psycopg2
from psycopg2 import pool, sql
from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import (
    PRIMARY_DATABASE_URL,
    derive_test_database_url,
    is_testing_mode,
)
from app.logger import get_logger

_log = get_logger("database")
_pool_lock = threading.Lock()
_pg_pool: pool.ThreadedConnectionPool | None = None
_active_pool_url: str | None = None
_engine = None
_SessionLocal = None
_db_ensured_urls: set[str] = set()
_forced_db_url: str | None = None


def get_active_database_url() -> str:
    """Return the active PostgreSQL URL (automatically isolated to _test DB during test runs)."""
    if _forced_db_url:
        return _forced_db_url
    url = derive_test_database_url(PRIMARY_DATABASE_URL) if is_testing_mode() else PRIMARY_DATABASE_URL
    if not url:
        raise RuntimeError("DATABASE_URL is not configured.")
    return url


def activate_test_database() -> str:
    """Force all database connections & pools onto the isolated test database (never the primary DB)."""
    global _forced_db_url
    os.environ["CARBON_TRACKER_TESTING"] = "1"
    test_url = derive_test_database_url(PRIMARY_DATABASE_URL)
    if not test_url:
        raise RuntimeError("Cannot derive TEST_DATABASE_URL because DATABASE_URL is not set.")
    primary_db = (urlparse(PRIMARY_DATABASE_URL or "").path or "").lstrip("/")
    test_db = (urlparse(test_url).path or "").lstrip("/")
    if primary_db and test_db == primary_db:
        raise RuntimeError(
            f"Refusing to run tests against primary database '{primary_db}'. Configure a distinct TEST_DATABASE_URL."
        )
    if _forced_db_url != test_url:
        _forced_db_url = test_url
        close_all_pools()
    return test_url


def close_all_pools() -> None:
    """Dispose active psycopg2 connection pool and SQLAlchemy engine cleanly."""
    global _pg_pool, _active_pool_url, _engine, _SessionLocal
    with _pool_lock:
        if _pg_pool is not None:
            try:
                _pg_pool.closeall()
            except Exception as exc:
                _log.warning("Error closing psycopg2 connection pool: %s", exc)
            _pg_pool = None
            _active_pool_url = None
        if _engine is not None:
            try:
                _engine.dispose()
            except Exception as exc:
                _log.warning("Error disposing SQLAlchemy engine: %s", exc)
            _engine = None
            _SessionLocal = None


def _normalize_sqlalchemy_url(db_url: str) -> str:
    if db_url.startswith("postgres://"):
        return db_url.replace("postgres://", "postgresql+psycopg2://", 1)
    if db_url.startswith("postgresql://"):
        return db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return db_url


def ensure_database_exists(target_url: str | None = None) -> None:
    """Verify target PostgreSQL database exists (and create it only if role has CREATEDB privileges)."""
    db_url = target_url or get_active_database_url()
    if db_url in _db_ensured_urls:
        return

    try:
        conn = psycopg2.connect(db_url, connect_timeout=5)
        conn.close()
        _db_ensured_urls.add(db_url)
        return
    except psycopg2.OperationalError as err:
        if "does not exist" not in str(err).lower():
            raise

    parsed = urlparse(db_url)
    target_db = (parsed.path or "").lstrip("/")
    if not target_db:
        raise ValueError("DATABASE_URL is missing a database name.")

    admin_bootstrap_url = os.getenv("ADMIN_DATABASE_URL") or urlunparse(parsed._replace(path="/postgres"))
    admin_conn = psycopg2.connect(admin_bootstrap_url, connect_timeout=5)
    admin_conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
    try:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (target_db,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_db)))
        _db_ensured_urls.add(db_url)
    finally:
        admin_conn.close()


class PooledConnectionProxy:
    """Wraps a psycopg2 pooled connection so `.close()` safely returns it to ThreadedConnectionPool."""

    def __init__(self, raw_conn, owning_pool: pool.ThreadedConnectionPool):
        self._conn = raw_conn
        self._pool = owning_pool
        self._returned = False

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def close(self):
        if self._returned or self._conn is None:
            return
        self._returned = True
        broken = bool(getattr(self._conn, "closed", 1))
        if not broken:
            try:
                self._conn.rollback()
            except Exception:
                broken = True
        try:
            self._pool.putconn(self._conn, close=broken)
        except Exception as exc:
            _log.warning("Failed returning connection to pool: %s", exc)
            try:
                self._conn.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()
        return False

    def __getattr__(self, item):
        return getattr(self._conn, item)


def _get_pg_pool() -> pool.ThreadedConnectionPool:
    global _pg_pool, _active_pool_url
    db_url = get_active_database_url()
    with _pool_lock:
        if _pg_pool is None or _active_pool_url != db_url:
            if _pg_pool is not None:
                try:
                    _pg_pool.closeall()
                except Exception:
                    pass
            ensure_database_exists(db_url)
            min_c = int(os.getenv("DB_POOL_MIN", "2"))
            max_c = int(os.getenv("DB_POOL_MAX", "20"))
            _pg_pool = pool.ThreadedConnectionPool(min_c, max_c, dsn=db_url, connect_timeout=5)
            _active_pool_url = db_url
        return _pg_pool


def get_connection() -> PooledConnectionProxy:
    """Checkout a live connection from the thread-safe PostgreSQL connection pool."""
    pg_pool = _get_pg_pool()
    raw_conn = pg_pool.getconn()
    # Lightweight health ping in case idle connection was terminated by Postgres
    if getattr(raw_conn, "closed", 0):
        pg_pool.putconn(raw_conn, close=True)
        raw_conn = pg_pool.getconn()
    return PooledConnectionProxy(raw_conn, pg_pool)


def get_pool_status() -> dict:
    """Return active connection pool diagnostics for /health and /metrics."""
    with _pool_lock:
        if _pg_pool is None:
            return {"initialized": False, "available_idle": 0, "in_use": 0, "maxconn": 0}
        idle = len(getattr(_pg_pool, "_pool", []))
        in_use = len(getattr(_pg_pool, "_used", {}))
        return {
            "initialized": True,
            "available_idle": idle,
            "in_use": in_use,
            "maxconn": _pg_pool.maxconn,
        }


def get_engine():
    """Return a singleton SQLAlchemy 2.0 Engine with bounded QueuePool."""
    global _engine
    db_url = get_active_database_url()
    if _engine is None or _active_pool_url not in (None, db_url):
        ensure_database_exists(db_url)
        _engine = create_engine(
            _normalize_sqlalchemy_url(db_url),
            pool_size=10,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=1800,
        )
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


def test_connection():
    """Verify PostgreSQL connectivity and list existing public tables."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name;"
            )
            return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()
