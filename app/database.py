import psycopg2
from app.config import DATABASE_URL


def get_connection():
    """Create and return a new PostgreSQL database connection."""
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL is not set in .env")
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
