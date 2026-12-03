# Database connection setup for PostgreSQL
# Configure DATABASE_URL in your .env file, e.g.:
# DATABASE_URL=postgresql://postgres:your_password@localhost:5432/carbon_tracker

from app.config import DATABASE_URL


def get_db_url():
    """Return the configured PostgreSQL connection URL."""
    return DATABASE_URL
