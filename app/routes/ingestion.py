import hashlib
import io
import json
import pandas as pd
from docx import Document
from fastapi import APIRouter, File, UploadFile, HTTPException
from app.database import get_connection
from app.services.classifier_service import classify_dataset

router = APIRouter(tags=["Ingestion"])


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


@router.get("/batches", summary="List Uploaded Batches")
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


@router.post("/upload", summary="Upload & Classify File")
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
