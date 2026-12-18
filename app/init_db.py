"""Idempotent PostgreSQL Schema & Reference Data Bootstrapper (Powered by SQLAlchemy 2.0 Models).

Can be executed standalone (`python -m app.init_db`) or called automatically at app startup
(`app/api.py` lifespan & `app/main.py` boot). On a fresh clone, it:
1. Automatically creates the target PostgreSQL database if missing (`ensure_database_exists()`),
2. Builds all 9 tables, constraints, and indexes directly from `app/models.py` (`Base.metadata.create_all`),
3. Seeds all 3 official data sources, 66 Scope 3 emission factors, and the initial Admin account.
"""
from decimal import Decimal
from sqlalchemy import select, text

from app.database import ensure_database_exists, get_engine, get_session_factory
from app.models import Base, DataSource, EmissionFactor, User
from app.services.auth_service import _hash_password

_initialized = False

DEFAULT_SOURCES = [
    ("EPA GHG Emission Factors Hub", 2025, "https://www.epa.gov/climateleadership/ghg-emission-factors-hub"),
    ("UK DEFRA Conversion Factors", 2024, "https://www.gov.uk/government/publications/greenhouse-gas-reporting-conversion-factors-2024"),
    ("EPA WARM v15.2", 2020, "https://www.epa.gov/warm"),
]

DEFAULT_FACTORS = [
    # Core & Granular Scope 3 Factors extracted from EPA Hub 2025, UK DEFRA 2024 v1.1, and EPA WARM v15.2
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_short", "passenger-km", 0.129822),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_medium", "passenger-km", 0.080842),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "flight_long", "passenger-km", 0.102150),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "rail", "passenger-km", 0.060120),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "rental_car", "km", 0.185523),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay", "room-night", 38.782051),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_petrol", "km", 0.164500),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_diesel", "km", 0.169840),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "bus", "passenger-km", 0.041403),
    ("UK DEFRA Conversion Factors", 7, "Commute", "metro", "passenger-km", 0.027800),
    ("UK DEFRA Conversion Factors", 7, "Commute", "bike", "km", 0.000000),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_mixed", "kg", 0.639341),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_paper", "kg", 0.022046),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "compost_food", "kg", 0.121254),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "incineration", "kg", 0.473994),
    ("UK DEFRA Conversion Factors", 7, "Commute", "two_wheeler", "km", 0.113670),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "auto_rickshaw", "km", 0.065000),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_ev", "km", 0.047440),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_mixed", "kg", 0.099208),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_cardboard", "kg", 0.121254),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_plastics", "kg", 0.242508),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_metals", "kg", 0.253532),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_glass", "kg", 0.055116),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "recycling_ewaste", "kg", 0.022046),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_paper", "kg", 0.981057),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_food", "kg", 0.749572),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_yard", "kg", 0.396832),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_plastics", "kg", 0.022046),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_ewaste", "kg", 0.022046),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "landfill_construction", "kg", 0.022046),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "compost_yard", "kg", 0.154324),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "compost_mixed_organics", "kg", 0.143300),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "anaerobic_digestion_food", "kg", 0.121254),
    ("EPA GHG Emission Factors Hub", 5, "Waste", "incineration_plastics", "kg", 2.579408),
    ("EPA WARM v15.2", 5, "Waste", "warm_landfill_msw_no_recovery", "kg", 1.629470),
    ("EPA WARM v15.2", 5, "Waste", "warm_landfill_msw_flaring", "kg", 0.816668),
    ("EPA WARM v15.2", 5, "Waste", "warm_landfill_msw_energy_recovery", "kg", 0.429223),
    ("EPA WARM v15.2", 5, "Waste", "warm_landfill_inert", "kg", 0.022327),
    ("EPA WARM v15.2", 5, "Waste", "warm_landfill_wood", "kg", 0.182889),
    ("EPA WARM v15.2", 5, "Waste", "warm_combustion_msw_gross", "kg", 0.428522),
    ("UK DEFRA Conversion Factors", 5, "Waste", "defra_landfill_commercial", "kg", 0.520334),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_domestic", "passenger-km", 0.272570),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_short_economy", "passenger-km", 0.182870),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_short_business", "passenger-km", 0.274300),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_long_economy", "passenger-km", 0.200110),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_long_business", "passenger-km", 0.580280),
    ("UK DEFRA Conversion Factors", 6, "Travel", "flight_international", "passenger-km", 0.175800),
    ("UK DEFRA Conversion Factors", 6, "Travel", "taxi", "km", 0.208050),
    ("UK DEFRA Conversion Factors", 6, "Travel", "travel_bus_coach", "passenger-km", 0.027170),
    ("UK DEFRA Conversion Factors", 6, "Travel", "rail_national_uk", "passenger-km", 0.035460),
    ("UK DEFRA Conversion Factors", 6, "Travel", "rail_international", "passenger-km", 0.004460),
    ("EPA GHG Emission Factors Hub", 6, "Travel", "light_duty_truck_suv", "km", 0.246459),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay_uk", "room-night", 10.400000),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay_us", "room-night", 16.100000),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay_india", "room-night", 58.900000),
    ("UK DEFRA Conversion Factors", 6, "Travel", "hotel_stay_singapore", "room-night", 24.500000),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_hybrid", "km", 0.126070),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_cng", "km", 0.175140),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_lpg", "km", 0.197180),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_phev", "km", 0.108520),
    ("UK DEFRA Conversion Factors", 7, "Commute", "car_unknown", "km", 0.166910),
    ("UK DEFRA Conversion Factors", 7, "Commute", "light_rail_tram", "passenger-km", 0.028600),
    ("UK DEFRA Conversion Factors", 7, "Commute", "local_bus_uk", "passenger-km", 0.108460),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "commuter_rail", "passenger-km", 0.083253),
    ("EPA GHG Emission Factors Hub", 7, "Commute", "motorcycle_us", "km", 0.233305),
    ("UK DEFRA Conversion Factors", 7, "Commute", "homeworking", "hour", 0.333780),
]


def init_database(force: bool = False):
    """Auto-create database, create all ORM model tables/indexes, and seed reference data."""
    global _initialized
    if _initialized and not force:
        return

    ensure_database_exists()
    engine = get_engine()

    # Create all 11 tables, constraints, and indexes directly from SQLAlchemy ORM models
    Base.metadata.create_all(bind=engine)

    # Non-destructive column sync & calculated_outcomes backfill for existing PostgreSQL installations
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS original_unit TEXT;"))
        conn.execute(text("ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS math_column TEXT;"))
        conn.execute(text("ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS calculation_formula TEXT;"))
        conn.execute(text("ALTER TABLE standardized_activities ADD COLUMN IF NOT EXISTS sent_to_gemini BOOLEAN NOT NULL DEFAULT FALSE;"))
        conn.execute(text("ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'SUCCESS';"))
        conn.execute(text("ALTER TABLE user_activity_logs ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'API';"))
        conn.execute(
            text(
                """
                INSERT INTO calculated_outcomes (
                    activity_id, batch_id, filename, ingested_by_user, scope_category,
                    status, raw_activity, activity_type, math_column, original_unit,
                    standard_value, standard_unit, factor_id, co2e_factor, factor_unit,
                    factor_used, calculation_formula, total_co2e_kg, total_co2e_tonnes,
                    sent_to_gemini, uncalculated_reason, date_occurred, department, employee_or_entity
                )
                SELECT
                    sa.activity_id,
                    sa.batch_id,
                    ub.filename,
                    ub.ingested_by_user,
                    sa.detected_category,
                    sa.status,
                    sa.activity_type,
                    sa.activity_type,
                    COALESCE(sa.math_column, '—'),
                    COALESCE(sa.original_unit, sa.standard_unit, '—'),
                    sa.standard_value,
                    sa.standard_unit,
                    ce.factor_id,
                    ef.co2e_factor,
                    ef.unit,
                    CASE
                        WHEN ce.factor_id IS NOT NULL AND ef.factor_id IS NOT NULL THEN
                            '#' || ef.factor_id || ' · ' || ef.activity_type || ' (' || ef.co2e_factor || ' kg/' || ef.unit || ') [' || COALESCE(ds.source_name, '') || ' ' || COALESCE(ds.version_year::text, '') || ']'
                        ELSE '— (Not Calculated)'
                    END,
                    COALESCE(
                        sa.calculation_formula,
                        CASE
                            WHEN ce.total_co2e_kg IS NOT NULL AND ef.co2e_factor IS NOT NULL THEN
                                COALESCE(sa.standard_value::text, '0') || ' ' || COALESCE(sa.standard_unit, '') || ' × ' || ef.co2e_factor || ' kg/' || COALESCE(ef.unit, '') || ' = ' || ce.total_co2e_kg || ' kg CO2e'
                            ELSE 'Not calculated — ' || COALESCE(sa.review_reason, 'Missing factor or quantity')
                        END
                    ),
                    ce.total_co2e_kg,
                    ce.total_co2e_tonnes,
                    COALESCE(sa.sent_to_gemini, FALSE),
                    sa.review_reason,
                    sa.date_occurred,
                    sa.department,
                    sa.employee_or_entity
                FROM standardized_activities sa
                JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                LEFT JOIN calculated_emissions ce ON sa.activity_id = ce.activity_id
                LEFT JOIN emission_factors ef ON ce.factor_id = ef.factor_id
                LEFT JOIN data_sources ds ON ef.source_id = ds.id
                WHERE NOT EXISTS (
                    SELECT 1 FROM calculated_outcomes co WHERE co.activity_id = sa.activity_id
                );
                """
            )
        )

    SessionLocal = get_session_factory()
    with SessionLocal() as session:
        # 1. Seed official factor repositories
        existing_sources = {
            ds.source_name: ds for ds in session.scalars(select(DataSource)).all()
        }
        for s_name, s_year, s_url in DEFAULT_SOURCES:
            if s_name not in existing_sources:
                ds = DataSource(source_name=s_name, version_year=s_year, url=s_url)
                session.add(ds)
                session.flush()
                existing_sources[s_name] = ds

        # 2. Seed Scope 3 emission factors without overwriting admin updates
        existing_types = set(
            session.scalars(select(EmissionFactor.activity_type)).all()
        )
        for src_name, scope_cat, cat_name, act_type, unit, factor_val in DEFAULT_FACTORS:
            if act_type not in existing_types:
                session.add(
                    EmissionFactor(
                        source_id=existing_sources[src_name].id,
                        scope_category=scope_cat,
                        category_name=cat_name,
                        activity_type=act_type,
                        unit=unit,
                        co2e_factor=Decimal(f"{factor_val:.6f}"),
                    )
                )
                existing_types.add(act_type)

        # 3. Seed default Admin account once without overwriting password changes
        admin_exists = session.scalar(
            select(User.user_id).where(User.email == "xyz@gmail.com")
        )
        if not admin_exists:
            session.add(
                User(
                    full_name="Admin",
                    email="xyz@gmail.com",
                    password_hash=_hash_password("123456"),
                    department="Administration",
                    role="admin",
                )
            )

        session.commit()

    _initialized = True


if __name__ == "__main__":
    init_database(force=True)
    print("Database, ORM model tables, and Scope 3 emission factors initialized successfully.")
