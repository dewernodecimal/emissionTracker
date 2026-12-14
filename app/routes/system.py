from fastapi import APIRouter
from app.database import get_connection
from app.ml.scope3_classifier import MODEL_BUNDLE_PATH

router = APIRouter(tags=["8. System & Health"])


@router.get("/", summary="API Welcome & Metadata")
def api_root():
    """Overview of the FrugalScientific Scope 3 Carbon Emission Tracker REST API."""
    return {
        "service": "FrugalScientific Scope 3 Carbon Emission Tracker API",
        "version": "1.0.0",
        "scope_coverage": [
            "Category 5: Waste Generated in Operations",
            "Category 6: Business Travel",
            "Category 7: Employee Commuting",
        ],
        "docs_url": "/docs",
    }


@router.get("/health", summary="Database & ML Model Health Check")
def health_check():
    """Verify PostgreSQL connectivity, seeded emission factor count, and trained ML model bundle status."""
    db_ok = False
    factor_count = 0
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM emission_factors;")
            factor_count = int(cur.fetchone()[0])
        db_ok = True
    except Exception:
        db_ok = False
    finally:
        if conn:
            conn.close()

    return {
        "status": "healthy" if (db_ok and MODEL_BUNDLE_PATH.exists()) else "degraded",
        "database_connected": db_ok,
        "seeded_emission_factors": factor_count,
        "ml_model_ready": MODEL_BUNDLE_PATH.exists(),
    }
