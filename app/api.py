from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.init_db import init_database
from app.routes import (
    auth,
    batches,
    dashboard,
    emissions,
    factors,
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
app.include_router(system.router)
