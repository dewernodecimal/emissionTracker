from contextlib import asynccontextmanager
import psycopg2
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from app.config import validate_startup_config
from app.database import close_all_pools
from app.init_db import init_database
from app.logger import get_logger, increment_metric, make_error_ref
from app.routes import (
    auth,
    batches,
    dashboard,
    emissions,
    factors,
    logs,
    review,
    system,
    uploads,
)

_log = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_startup_config()
    init_database()
    yield
    close_all_pools()


tags_metadata = [
    {"name": "1. Authentication", "description": "Register accounts (with email verification & rate limits), authenticate, refresh tokens, and revoke sessions (`/auth/*`)."},
    {"name": "2. File Upload & Pipeline", "description": "Streaming size-checked, zip-bomb-guarded table extraction, PII-masked Scope 3 classification, and atomic CO2e ingestion (`/uploads/*`)."},
    {"name": "3. Upload Batches", "description": "SQL-paginated upload batch lookup and cascade deletion (`/batches/*`)."},
    {"name": "4. Calculated Emissions", "description": "Query, filter, summarize, and audit Scope 3 emission outcomes (`/emissions/*`)."},
    {"name": "5. Review List (Exceptions)", "description": "Inspect, summarize, resolve, or dismiss unmatched/Unknown rows (`/review/*`)."},
    {"name": "6. Dashboard & Analytics", "description": "SQL-aggregated ESG KPI cards, Scope 3 category breakdown, and recent upload feeds (`/dashboard/*`)."},
    {"name": "7. Emission Factors (Admin)", "description": "Manage EPA/DEFRA/WARM Scope 3 conversion factors with automatic historical recalculation (`/factors/*`)."},
    {"name": "8. System & Health", "description": "Service metadata, DB pool health checks, and Prometheus `/metrics`."},
    {"name": "9. User Activity Logs", "description": "Audit log of UI and API user actions, failures, and denied access (`/logs/*`)."},
]

app = FastAPI(
    title="FrugalScientific Scope 3 Carbon Emission Tracker API",
    description=(
        "Modular REST API for ingesting operational datasets (CSV, Excel, Word), classifying Scope 3 "
        "Categories 5/6/7 with a trained TF-IDF + LogisticRegression classifier (with PII-masked Gemini fallback), "
        "standardizing units, and calculating CO2e against official EPA & UK DEFRA emission factors.\n\n"
        "**Quick Start in Swagger:**\n"
        "1. Expand **1. Authentication -> POST /auth/login** to obtain an `access_token`.\n"
        "2. Click **Authorize** (top right) and paste your `access_token`."
    ),
    version="1.1.0",
    openapi_tags=tags_metadata,
    lifespan=lifespan,
)


@app.middleware("http")
async def telemetry_and_security_headers_middleware(request: Request, call_next):
    increment_metric("http_requests_total")
    response = await call_next(request)
    if response.status_code >= 400:
        increment_metric("http_errors_total")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.include_router(auth.router)
app.include_router(uploads.router)
app.include_router(batches.router)
app.include_router(emissions.router)
app.include_router(review.router)
app.include_router(dashboard.router)
app.include_router(factors.router)
app.include_router(logs.router)
app.include_router(system.router)


# ── Structured User-Friendly Error Handlers (Logged Server-Side, Sanitized Client-Side) ──
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    messages = []
    for err in exc.errors():
        loc = " -> ".join(str(p) for p in err.get("loc", []) if p != "body")
        msg = err.get("msg", "Invalid value")
        messages.append(f"{loc}: {msg}" if loc else msg)
    friendly = "; ".join(messages) or "Invalid request parameters provided."
    return JSONResponse(
        status_code=422,
        content={"detail": friendly, "error_code": "VALIDATION_ERROR"},
    )


@app.exception_handler(psycopg2.Error)
@app.exception_handler(SQLAlchemyError)
async def database_exception_handler(request: Request, exc: Exception):
    err_ref = make_error_ref()
    _log.exception("Database error on %s %s [%s]", request.method, request.url.path, err_ref)
    return JSONResponse(
        status_code=503,
        content={
            "detail": f"A database error occurred while processing your request (Ref: {err_ref}). Please try again.",
            "error_code": "DATABASE_ERROR",
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    err_ref = make_error_ref()
    _log.exception("Unhandled server error on %s %s [%s]", request.method, request.url.path, err_ref)
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"An unexpected server error occurred while processing your request (Ref: {err_ref}). Please try again.",
            "error_code": "INTERNAL_SERVER_ERROR",
        },
    )
