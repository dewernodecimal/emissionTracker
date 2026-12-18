"""Versioned SQL Database Migration Runner (`migrations/versions/*.sql`).

Replaces ad-hoc `create_all()` + runtime `CREATE TABLE IF NOT EXISTS` calls with
versioned, checksum-verified migrations tracked in PostgreSQL `schema_migrations`.
"""
import hashlib
from pathlib import Path
from app.database import get_connection
from app.logger import get_logger

_log = get_logger("migrations")
MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations" / "versions"


def _compute_checksum(sql_text: str) -> str:
    normalized = sql_text.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def run_migrations() -> list[str]:
    """Apply all pending SQL migrations in version order atomically and record checksums."""
    if not MIGRATIONS_DIR.exists():
        raise RuntimeError(f"Migrations directory missing at {MIGRATIONS_DIR}")

    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"), key=lambda p: p.name)
    applied_now: list[str] = []

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    checksum TEXT NOT NULL,
                    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT version, checksum FROM schema_migrations ORDER BY version;")
            existing = {row[0]: row[1] for row in cur.fetchall()}

        for sql_path in migration_files:
            version = sql_path.stem.split("_", 1)[0]
            sql_text = sql_path.read_text(encoding="utf-8")
            checksum = _compute_checksum(sql_text)

            if version in existing:
                if existing[version] != checksum:
                    _log.warning(
                        "Migration %s (%s) checksum changed since initial apply (recorded=%s, current=%s).",
                        version, sql_path.name, existing[version][:10], checksum[:10],
                    )
                continue

            _log.info("Applying database migration %s (%s)...", version, sql_path.name)
            try:
                with conn.cursor() as cur:
                    cur.execute(sql_text)
                    cur.execute(
                        """
                        INSERT INTO schema_migrations (version, filename, checksum)
                        VALUES (%s, %s, %s);
                        """,
                        (version, sql_path.name, checksum),
                    )
                conn.commit()
                applied_now.append(sql_path.name)
            except Exception:
                conn.rollback()
                _log.exception("Failed applying migration %s (%s)", version, sql_path.name)
                raise

        return applied_now
    finally:
        conn.close()


if __name__ == "__main__":
    applied = run_migrations()
    if applied:
        print(f"Applied {len(applied)} migration(s): {', '.join(applied)}")
    else:
        print("Database schema is up to date (no pending migrations).")
