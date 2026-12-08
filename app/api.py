import hashlib
import io
import json
import pandas as pd
from docx import Document
from fastapi import FastAPI, File, UploadFile, HTTPException
from pydantic import BaseModel
from app.database import get_connection
from app.services.classifier_service import classify_dataset
from app.services.auth_service import register_user, authenticate_user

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


class SignUpRequest(BaseModel):
    full_name: str
    email: str
    password: str
    department: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/signup", tags=["Authentication"], summary="Create User Account")
def signup(payload: SignUpRequest):
    """Register a new user in PostgreSQL."""
    ok, result = register_user(payload.full_name, payload.email, payload.password, payload.department)
    if not ok:
        raise HTTPException(status_code=400, detail=result)
    return {"message": "Account created successfully", "user": result}


@app.post("/login", tags=["Authentication"], summary="User Login")
def login(payload: LoginRequest):
    """Verify user credentials against PostgreSQL."""
    ok, result = authenticate_user(payload.email, payload.password)
    if not ok:
        raise HTTPException(status_code=401, detail=result)
    return {"message": "Login successful", "user": result}


def _parse_uploaded_file(filename: str, content: bytes) -> pd.DataFrame:
    """Parse CSV, Excel, or Word (.docx) bytes into a DataFrame."""
    buf = io.BytesIO(content)
    if filename.endswith(".csv"):
        return pd.read_csv(buf)
    if filename.endswith((".xlsx", ".xls")):
        return pd.read_excel(buf)
    if filename.endswith(".docx"):
        doc = Document(buf)
        if doc.tables:
            all_rows, headers = [], None
            for table in doc.tables:
                for i, row in enumerate(table.rows):
                    cells = [c.text.strip() for c in row.cells]
                    if i == 0 and headers is None:
                        headers = cells
                    elif cells != headers:
                        all_rows.append(cells)
            if headers and all_rows:
                return pd.DataFrame(all_rows, columns=headers)
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        if paragraphs:
            return pd.DataFrame({"document_text": paragraphs})
        return pd.DataFrame()
    raise HTTPException(status_code=400, detail="Unsupported file type.")


@app.get("/", tags=["System"], summary="Health Check")
def health_check():
    """Confirm that the API server is online."""
    return {"status": "ok", "message": "Carbon Tracker API is running"}


@app.get("/factors", tags=["Reference Data"], summary="List Emission Factors")
def get_emission_factors():
    """Return all seeded EPA/DEFRA emission factors from PostgreSQL."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ef.factor_id, ds.source_name, ef.scope_category,
                       ef.category_name, ef.activity_type, ef.unit, ef.co2e_factor
                FROM emission_factors ef
                JOIN data_sources ds ON ef.source_id = ds.id
                ORDER BY ef.scope_category, ef.activity_type;
            """)
            rows = cur.fetchall()
        return [
            {
                "factor_id": r[0],
                "source": r[1],
                "scope_category": r[2],
                "category_name": r[3],
                "activity_type": r[4],
                "unit": r[5],
                "co2e_factor": float(r[6]),
            }
            for r in rows
        ]
    finally:
        conn.close()


@app.get("/batches", tags=["Ingestion"], summary="List Uploaded Batches")
def get_upload_batches():
    """Return all uploaded file batches logged in PostgreSQL."""
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT batch_id, filename, upload_timestamp, total_records,
                       file_size_bytes, raw_columns, ingested_by_user
                FROM upload_batches
                ORDER BY upload_timestamp DESC;
            """)
            rows = cur.fetchall()
        return [
            {
                "batch_id": r[0],
                "filename": r[1],
                "upload_timestamp": r[2].isoformat() if r[2] else None,
                "total_records": r[3],
                "file_size_bytes": r[4],
                "raw_columns": r[5],
                "ingested_by_user": r[6],
            }
            for r in rows
        ]
    finally:
        conn.close()


@app.post("/upload", tags=["Ingestion"], summary="Upload & Classify File")
async def upload_and_classify(file: UploadFile = File(...), ingested_by: str = "api_user"):
    """Upload a CSV, Excel, or Word (.docx) file, classify it with Gemini AI, and log the batch in PostgreSQL."""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    df = _parse_uploaded_file(file.filename, content)
    if df.empty:
        raise HTTPException(status_code=400, detail="File contains no data.")

    file_hash = hashlib.sha256(content).hexdigest()
    result = classify_dataset(df)

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO upload_batches
                    (filename, total_records, file_size_bytes, file_hash_sha256, raw_columns, ingested_by_user)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                ON CONFLICT (file_hash_sha256) DO UPDATE
                    SET filename = EXCLUDED.filename
                RETURNING batch_id;
                """,
                (
                    file.filename,
                    int(df.shape[0]),
                    len(content),
                    file_hash,
                    json.dumps(df.columns.tolist()),
                    ingested_by,
                ),
            )
            batch_id = cur.fetchone()[0]
        conn.commit()
    finally:
        conn.close()

    return {
        "batch_id": batch_id,
        "filename": file.filename,
        "rows": int(df.shape[0]),
        "columns": df.columns.tolist(),
        "categories": result["categories"],
        "reason": result["reason"],
    }
