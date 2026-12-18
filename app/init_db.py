"""Idempotent PostgreSQL Migration & Official Emission Factor Bootstrapper.

On startup (`app/api.py` lifespan or `python -m app.init_db`):
1. Validates all required startup security & configuration settings (`validate_startup_config`),
2. Applies versioned SQL migrations (`run_migrations`),
3. Seeds the 3 official factor repositories and 66 Scope 3 emission factors,
4. Optionally bootstraps an initial Admin account ONLY if `ADMIN_EMAIL` and
   `ADMIN_INITIAL_PASSWORD` (>= 12 chars) are explicitly provided in environment variables
   (no hardcoded default admin credentials exist anywhere in code).
"""
from decimal import Decimal
from sqlalchemy import select

from app.config import ADMIN_EMAIL, ADMIN_INITIAL_PASSWORD, validate_startup_config
from app.database import ensure_database_exists, get_active_database_url, get_session_factory
from app.logger import get_logger
from app.migrations_runner import run_migrations
from app.models import DataSource, EmissionFactor, User

_log = get_logger("init_db")
_initialized_urls: set[str] = set()

DEFAULT_SOURCES = [
    ("EPA GHG Emission Factors Hub", 2025, "https://www.epa.gov/climateleadership/ghg-emission-factors-hub"),
    ("UK DEFRA Conversion Factors", 2024, "https://www.gov.uk/government/publications/greenhouse-gas-reporting-conversion-factors-2024"),
    ("EPA WARM v15.2", 2020, "https://www.epa.gov/warm"),
]

DEFAULT_FACTORS = [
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
    """Validate config, run versioned SQL migrations, and seed official reference data."""
    active_url = get_active_database_url()
    validate_startup_config(active_url)

    if active_url in _initialized_urls and not force:
        return

    ensure_database_exists(active_url)
    run_migrations()

    # Import password hasher after config validation
    from app.services.auth_service import _hash_password, purge_weak_default_admin

    purge_weak_default_admin()

    SessionLocal = get_session_factory()
    with SessionLocal() as session:
        existing_sources = {
            ds.source_name: ds for ds in session.scalars(select(DataSource)).all()
        }
        for s_name, s_year, s_url in DEFAULT_SOURCES:
            if s_name not in existing_sources:
                ds = DataSource(source_name=s_name, version_year=s_year, url=s_url)
                session.add(ds)
                session.flush()
                existing_sources[s_name] = ds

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

        # Bootstrap initial Admin ONLY when ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD are provided via env
        if ADMIN_EMAIL and ADMIN_INITIAL_PASSWORD:
            admin_exists = session.scalar(
                select(User.user_id).where(User.email == ADMIN_EMAIL)
            )
            if not admin_exists:
                session.add(
                    User(
                        full_name="Administrator",
                        email=ADMIN_EMAIL,
                        password_hash=_hash_password(ADMIN_INITIAL_PASSWORD),
                        department="Administration",
                        role="admin",
                        email_verified=True,
                    )
                )
                _log.info("Bootstrapped initial administrator account for %s from environment.", ADMIN_EMAIL)

        session.commit()

    _initialized_urls.add(active_url)


if __name__ == "__main__":
    init_database(force=True)
    print("Database migrations and Scope 3 emission factors initialized successfully.")
