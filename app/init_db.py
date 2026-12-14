"""Idempotent PostgreSQL Schema & Reference Data Bootstrapper.

Can be executed standalone (`python -m app.init_db`) or called automatically at app startup
so a fresh clone initializes all 7 tables, indexes, and official Scope 3 emission factors cleanly.
"""
from app.database import get_connection
from app.services.auth_service import _hash_password

_initialized = False

DEFAULT_FACTORS = [
    # Category 6: Business Travel
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_short", "passenger-km", 0.158),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_medium", "passenger-km", 0.130),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_long", "passenger-km", 0.148),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "rail", "passenger-km", 0.035),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "rental_car", "km", 0.171),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay", "room-night", 26.500),
    # Category 7: Employee Commuting
    ("EPA GHG Emission Factors Hub", 7, "Commute", "car_petrol", "km", 0.171),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "car_diesel", "km", 0.168),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_ev", "km", 0.050),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "two_wheeler", "km", 0.053),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "auto_rickshaw", "km", 0.065),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "bus", "passenger-km", 0.089),
    ("UK DEFRA Conversion Factors", 7, "Commute", "metro", "passenger-km", 0.029),
    ("UK DEFRA Conversion Factors", 7, "Commute", "bike", "km", 0.000),
    # Category 5: Waste Generated in Operations
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_mixed", "kg", 0.520),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_paper", "kg", 0.021),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_mixed", "kg", 0.021),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "compost_food", "kg", 0.010),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "incineration", "kg", 0.021),
]


def init_database(force: bool = False):
    """Create all tables, columns, indexes, reference factors, and initial admin if not present."""
    global _initialized
    if _initialized and not force:
        return

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS data_sources (
                    id SERIAL PRIMARY KEY,
                    source_name TEXT NOT NULL,
                    version_year INTEGER,
                    url TEXT
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id SERIAL PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    department TEXT,
                    role TEXT DEFAULT 'employee',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS emission_factors (
                    factor_id SERIAL PRIMARY KEY,
                    source_id INTEGER NOT NULL REFERENCES data_sources(id),
                    scope_category INTEGER NOT NULL CHECK (scope_category IN (5, 6, 7)),
                    category_name TEXT NOT NULL,
                    activity_type TEXT NOT NULL,
                    unit TEXT NOT NULL,
                    co2e_factor NUMERIC(12, 6) NOT NULL
                );

                CREATE TABLE IF NOT EXISTS upload_batches (
                    batch_id SERIAL PRIMARY KEY,
                    filename TEXT NOT NULL,
                    upload_timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    total_records INTEGER,
                    file_size_bytes INTEGER,
                    file_hash_sha256 TEXT,
                    raw_columns JSONB,
                    ingested_by_user TEXT,
                    detected_category TEXT,
                    confidence_score REAL,
                    decided_by TEXT
                );

                CREATE TABLE IF NOT EXISTS standardized_activities (
                    activity_id SERIAL PRIMARY KEY,
                    batch_id INTEGER NOT NULL REFERENCES upload_batches(batch_id) ON DELETE CASCADE,
                    detected_category INTEGER CHECK (detected_category IN (5, 6, 7)),
                    confidence_score REAL CHECK (confidence_score >= 0.0 AND confidence_score <= 1.0),
                    status TEXT DEFAULT 'calculated',
                    activity_type TEXT NOT NULL,
                    date_occurred DATE,
                    department TEXT,
                    employee_or_entity TEXT,
                    raw_payload JSONB,
                    standard_value NUMERIC(14, 4),
                    standard_unit TEXT,
                    review_reason TEXT
                );

                CREATE TABLE IF NOT EXISTS calculated_emissions (
                    calc_id SERIAL PRIMARY KEY,
                    activity_id INTEGER NOT NULL UNIQUE REFERENCES standardized_activities(activity_id) ON DELETE CASCADE,
                    factor_id INTEGER NOT NULL REFERENCES emission_factors(factor_id),
                    total_co2e_kg NUMERIC(14, 4) NOT NULL,
                    total_co2e_tonnes NUMERIC(14, 6) NOT NULL,
                    calculated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS factor_change_logs (
                    log_id SERIAL PRIMARY KEY,
                    factor_id INTEGER NOT NULL REFERENCES emission_factors(factor_id),
                    activity_type TEXT NOT NULL,
                    old_factor NUMERIC(12, 6) NOT NULL,
                    new_factor NUMERIC(12, 6) NOT NULL,
                    changed_by TEXT NOT NULL,
                    reason TEXT,
                    changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS user_sessions (
                    session_id TEXT PRIMARY KEY,
                    jwt_token TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
                CREATE INDEX IF NOT EXISTS idx_activities_batch ON standardized_activities(batch_id);
                CREATE INDEX IF NOT EXISTS idx_activities_type ON standardized_activities(activity_type);
                CREATE INDEX IF NOT EXISTS idx_emissions_factor ON calculated_emissions(factor_id);
                CREATE INDEX IF NOT EXISTS idx_factors_lookup ON emission_factors(scope_category, activity_type);
            """)

            # Seed official factor repositories if empty
            cur.execute("SELECT COUNT(*) FROM data_sources;")
            if cur.fetchone()[0] == 0:
                cur.execute("""
                    INSERT INTO data_sources (source_name, version_year, url) VALUES
                    ('EPA GHG Emission Factors Hub', 2025, 'https://www.epa.gov/climateleadership/ghg-emission-factors-hub'),
                    ('UK DEFRA Conversion Factors', 2025, 'https://www.gov.uk/government/publications/greenhouse-gas-reporting-conversion-factors-2025');
                """)

            cur.execute("SELECT id, source_name FROM data_sources;")
            source_map = {name: sid for sid, name in cur.fetchall()}

            for src_name, scope_cat, cat_name, act_type, unit, factor_val in DEFAULT_FACTORS:
                cur.execute("SELECT 1 FROM emission_factors WHERE activity_type = %s;", (act_type,))
                if not cur.fetchone():
                    cur.execute(
                        """
                        INSERT INTO emission_factors
                            (source_id, scope_category, category_name, activity_type, unit, co2e_factor)
                        VALUES (%s, %s, %s, %s, %s, %s);
                        """,
                        (source_map[src_name], scope_cat, cat_name, act_type, unit, factor_val),
                    )

            # Seed default admin once without overwriting future password updates
            cur.execute(
                """
                INSERT INTO users (full_name, email, password_hash, department, role)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (email) DO NOTHING;
                """,
                ("Admin", "xyz@gmail.com", _hash_password("123456"), "Administration", "admin"),
            )

        conn.commit()
        _initialized = True
    finally:
        conn.close()


if __name__ == "__main__":
    init_database(force=True)
    print("Database schema and Scope 3 emission factors initialized successfully.")
