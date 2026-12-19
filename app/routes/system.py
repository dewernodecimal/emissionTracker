from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse
from app.config import GEMINI_API_KEY, GEMINI_DATA_SHARING_ENABLED
from app.database import get_connection, get_pool_status
from app.logger import get_logger, get_metrics_snapshot
from app.ml.scope3_classifier import MODEL_BUNDLE_PATH
from app.routes.deps import require_admin

router = APIRouter(tags=["8. System & Health"])
_log = get_logger("system")


@router.get("/", summary="API Welcome & Metadata")
def api_root():
    """Overview of the FrugalScientific Scope 3 Carbon Emission Tracker REST API."""
    return {
        "service": "FrugalScientific Scope 3 Carbon Emission Tracker API",
        "version": "1.1.0",
        "scope_coverage": [
            "Category 5: Waste Generated in Operations",
            "Category 6: Business Travel",
            "Category 7: Employee Commuting",
        ],
        "docs_url": "/docs",
    }


@router.get("/health", summary="Database Pool, Audit Log & ML Model Health Check")
def health_check():
    """Verify PostgreSQL pool connectivity, schema migrations, emission factor count, and ML model status."""
    db_ok = False
    factor_count = 0
    migrations_applied = 0
    conn = None
    try:
        conn = get_connection()
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM emission_factors;")
            factor_count = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM schema_migrations;")
            migrations_applied = int(cur.fetchone()[0])
        db_ok = True
    except Exception:
        _log.exception("Health check database probe failed")
        db_ok = False
    finally:
        if conn:
            conn.close()

    metrics = get_metrics_snapshot()
    audit_healthy = metrics.get("audit_log_failures_total", 0) == 0
    overall_ok = db_ok and MODEL_BUNDLE_PATH.exists()

    return {
        "status": "healthy" if overall_ok else "degraded",
        "database_connected": db_ok,
        "db_pool": get_pool_status(),
        "migrations_applied": migrations_applied,
        "seeded_emission_factors": factor_count,
        "ml_model_ready": MODEL_BUNDLE_PATH.exists(),
        "gemini_configured": bool(GEMINI_API_KEY),
        "gemini_data_sharing_enabled": GEMINI_DATA_SHARING_ENABLED,
        "audit_logging_healthy": audit_healthy,
        "counters": metrics,
    }


@router.get("/metrics", response_class=PlainTextResponse, summary="Prometheus Observability Metrics (Admin Only)")
def prometheus_metrics(admin_user: dict = Depends(require_admin)):
    """Expose Prometheus-formatted operational counters & connection pool gauges for monitoring."""
    snap = get_metrics_snapshot()
    pool_info = get_pool_status()
    lines = [
        "# HELP carbon_tracker_info Service build metadata",
        "# TYPE carbon_tracker_info gauge",
        'carbon_tracker_info{version="1.1.0"} 1',
    ]
    for key, val in sorted(snap.items()):
        lines.append(f"# TYPE carbon_tracker_{key} counter")
        lines.append(f"carbon_tracker_{key} {int(val)}")

    lines.append("# TYPE carbon_tracker_db_pool_in_use gauge")
    lines.append(f"carbon_tracker_db_pool_in_use {int(pool_info.get('in_use', 0))}")
    lines.append("# TYPE carbon_tracker_db_pool_idle gauge")
    lines.append(f"carbon_tracker_db_pool_idle {int(pool_info.get('available_idle', 0))}")
    return "\n".join(lines) + "\n"
