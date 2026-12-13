from fastapi import FastAPI
from app.routes import auth, ingestion, factors

tags_metadata = [
    {"name": "Authentication", "description": "Sign up and log in with PostgreSQL user accounts."},
    {"name": "System", "description": "Check if the API server is running."},
    {"name": "Ingestion", "description": "Upload files, classify with AI, and view upload history."},
    {"name": "Reference Data", "description": "View Scope 3 emission factors stored in PostgreSQL."},
]

app = FastAPI(
    title="Scope 3 Carbon Emission Tracker API",
    description="Simple REST API for uploading activity files, classifying them with Gemini AI, and querying Scope 3 emission factors.",
    version="0.1.0",
    openapi_tags=tags_metadata,
)

app.include_router(auth.router)
app.include_router(ingestion.router)
app.include_router(factors.router)


@app.get("/", tags=["System"], summary="Health Check")
def health_check():
    """Confirm that the API server is online."""
    return {"status": "ok", "message": "Carbon Tracker API is running"}
