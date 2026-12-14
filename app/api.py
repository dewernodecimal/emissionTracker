from contextlib import asynccontextmanager
from fastapi import FastAPI
from app.init_db import init_database
from app.routes import auth, factors, ingestion


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_database()
    yield


tags_metadata = [
    {"name": "Authentication", "description": "Sign up or log in to obtain a 30-minute JWT Bearer access_token."},
    {"name": "Ingestion", "description": "Upload CSV/Excel/Word files, classify Scope 3 categories, calculate CO2e, and resolve review items."},
    {"name": "Reference Data (Admin)", "description": "View and manage EPA/DEFRA Scope 3 emission factors and change logs (Admin role required)."},
    {"name": "System", "description": "Health check endpoint."},
]

app = FastAPI(
    title="FrugalScientific Scope 3 Carbon Emission Tracker API",
    description=(
        "REST API for ingesting multi-format operational files (CSV, Excel, Word), classifying Scope 3 "
        "Categories 5/6/7 with a trained TF-IDF + LogisticRegression classifier (with Gemini fallback), "
        "converting units, and calculating CO2e against EPA/DEFRA emission factors.\n\n"
        "**Quick Start in Swagger:**\n"
        "1. Call **POST /login** to get an `access_token`.\n"
        "2. Click **Authorize** (top right) and paste your `access_token`."
    ),
    version="1.0.0",
    openapi_tags=tags_metadata,
    lifespan=lifespan,
)

app.include_router(auth.router)
app.include_router(ingestion.router)
app.include_router(factors.router)


@app.get("/", tags=["System"], summary="Health Check")
def health_check():
    """Confirm that the API server is online."""
    return {"status": "ok", "message": "Carbon Tracker API is running"}
