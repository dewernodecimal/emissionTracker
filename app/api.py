from contextlib import asynccontextmanager
import psycopg2
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from app.init_db import init_database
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_database()
    yield


tags_metadata = [
    {"name": "1. Authentication", "description": "Register accounts, authenticate, and inspect active JWT sessions (`/auth/*`)."},
    {"name": "2. File Upload & Pipeline", "description": "Step-by-step dry-run table extraction, Scope 3 classification preview, and full CO2e ingestion (`/uploads/*`)."},
    {"name": "3. Upload Batches", "description": "Inspect, filter, drill into, or delete uploaded file batches (`/batches/*`)."},
    {"name": "4. Calculated Emissions", "description": "Query, filter, summarize, and audit calculated Scope 3 emission rows (`/emissions/*`)."},
    {"name": "5. Review List (Exceptions)", "description": "Inspect, summarize, resolve, or dismiss unmatched/incomplete rows (`/review/*`)."},
    {"name": "6. Dashboard & Analytics", "description": "ESG KPI cards, Scope 3 category breakdown, and recent upload feeds (`/dashboard/*`)."},
    {"name": "7. Emission Factors (Admin)", "description": "Manage EPA/DEFRA Scope 3 conversion factors and governance audit logs (`/factors/*`)."},
    {"name": "8. System & Health", "description": "Service metadata and live PostgreSQL + ML model health checks."},
    {"name": "9. User Activity Logs", "description": "Audit log of UI and API user actions such as uploads, deletions, logins, factor edits, and exports (`/logs/*`)."},
]

app = FastAPI(
    title="FrugalScientific Scope 3 Carbon Emission Tracker API",
    description=(
        "Modular REST API for ingesting operational datasets (CSV, Excel, Word), classifying Scope 3 "
        "Categories 5/6/7 with a trained TF-IDF + LogisticRegression classifier (with Gemini fallback), "
        "standardizing units, and calculating CO2e against official EPA & UK DEFRA emission factors.\n\n"
        "**Quick Start in Swagger:**\n"
        "1. Expand **1. Authentication -> POST /auth/login** to obtain an `access_token`.\n"
        "2. Click **Authorize** (top right) and paste your `access_token`."
    ),
    version="1.0.0",
    openapi_tags=tags_metadata,
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(uploads.router)
app.include_router(batches.router)
app.include_router(emissions.router)
app.include_router(review.router)
app.include_router(dashboard.router)
app.include_router(factors.router)
app.include_router(logs.router)
app.include_router(system.router)


# ── Week 7: Structured User-Friendly Error Handlers (No Raw Stack Traces) ──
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
    return JSONResponse(
        status_code=503,
        content={
            "detail": "A database error occurred while processing your request. Please verify your input and try again.",
            "error_code": "DATABASE_ERROR",
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An unexpected server error occurred while processing your request. Please check your file or try again.",
            "error_code": "INTERNAL_SERVER_ERROR",
        },
    )
