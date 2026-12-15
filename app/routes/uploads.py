import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from app.config import MAX_FILE_SIZE_BYTES, MAX_FILE_SIZE_MB
from app.routes.deps import get_current_user
from app.services.calculation_service import ingest_and_calculate_tables
from app.services.column_mapper import map_columns
from app.services.db_service import log_upload_batch
from app.services.table_service import process_uploaded_bytes

router = APIRouter(prefix="/uploads", tags=["2. File Upload & Pipeline"])


async def _parse_upload(file: UploadFile) -> tuple[bytes, dict]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty (0 bytes).")
    if len(content) > MAX_FILE_SIZE_BYTES:
        mb = len(content) / (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"'{file.filename}' is {mb:.1f} MB — exceeds the {MAX_FILE_SIZE_MB} MB limit.",
        )
    try:
        parsed = process_uploaded_bytes(file.filename, content)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        raise HTTPException(status_code=400, detail=f"Could not parse '{file.filename}': {err}")

    if not parsed["has_table"]:
        raise HTTPException(status_code=422, detail=parsed["message"])
    return content, parsed


@router.post("/preview-tables", summary="Step 1: Preview Extracted Tables (Dry Run, No DB Write)")
async def preview_extracted_tables(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Run read_tables() and wide-month unpivoting on CSV/Excel/Word to preview clean headers and rows without saving."""
    _, parsed = await _parse_upload(file)
    tables_out = []
    for t in parsed["tables"]:
        df_t = t["calc_df"]
        tables_out.append({
            "table_index": t["index"],
            "skipped_title_or_note": t["title"],
            "was_unpivoted": t["was_unpivoted"],
            "headers": df_t.columns.tolist(),
            "row_count": int(df_t.shape[0]),
            "preview_rows": df_t.head(15).to_dict(orient="records"),
        })
    return {
        "filename": file.filename,
        "tables_found": len(tables_out),
        "tables": tables_out,
    }


@router.post("/classify-only", summary="Step 2: Classify & Map Columns (Dry Run, No DB Write)")
async def classify_and_map_dry_run(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Extract all tables, run the trained Scope 3 ML classifier (+ Gemini fallback), and preview column mapping without saving."""
    _, parsed = await _parse_upload(file)
    clf = parsed["classification"]
    table_previews = []
    for t in parsed["tables"]:
        df_t = t["calc_df"]
        t_cat = t["classification"]["categories"]
        primary_cat = t_cat.split(",")[0].strip() if t_cat else "Unknown"
        col_map = map_columns(df_t, primary_cat)
        table_previews.append({
            "table_index": t["index"],
            "row_count": int(df_t.shape[0]),
            "category": t_cat,
            "confidence": t["classification"]["confidence"],
            "reason": t["classification"]["reason"],
            "column_mapping": col_map["mapping"],
            "header_unit_hint": col_map["header_unit_hint"],
            "is_one_way_distance": col_map["is_one_way_distance"],
        })
    return {
        "filename": file.filename,
        "overall_categories": clf["categories"],
        "overall_confidence": clf["confidence"],
        "reason": clf["reason"],
        "tables": table_previews,
    }


@router.post("/ingest", summary="Step 3: Full Pipeline (Extract, Classify, Convert Units & Calculate CO2e)")
async def ingest_and_calculate_file(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Run the complete Scope 3 ingestion pipeline across all sheets/tables and persist results in PostgreSQL."""
    content, parsed = await _parse_upload(file)
    df = parsed["primary_df"]
    all_tables = parsed["tables"]
    clf = parsed["classification"]

    total_rows_all = sum(int(t["calc_df"].shape[0]) for t in all_tables)
    combined_cols = []
    for t in all_tables:
        for col in t["calc_df"].columns.tolist():
            if col not in combined_cols:
                combined_cols.append(col)

    batch_id = log_upload_batch(
        file.filename,
        df,
        content,
        current_user["email"],
        detected_category=clf["categories"],
        confidence_score=clf["confidence"],
        decided_by=clf["decided_by"],
        total_records_override=total_rows_all,
        all_columns=combined_cols,
    )

    calc_summary = None
    if clf["categories"] != "Unknown":
        calc_summary = ingest_and_calculate_tables(
            batch_id=batch_id,
            tables=all_tables,
        )

    tables_preview = []
    for t in all_tables:
        df_disp = t["df"].head(300)
        clean_df = df_disp.astype(object).where(pd.notna(df_disp), None)
        tables_preview.append({
            "index": t["index"],
            "title": t["title"],
            "columns": clean_df.columns.tolist(),
            "rows": clean_df.to_dict(orient="records"),
            "calc_row_count": int(t["calc_df"].shape[0]),
        })

    return {
        "batch_id": batch_id,
        "filename": file.filename,
        "tables_found": len(all_tables),
        "skipped_title_text": parsed["primary_title"],
        "headers": combined_cols,
        "total_rows": total_rows_all,
        "categories": clf["categories"],
        "confidence": clf["confidence"],
        "reason": clf["reason"],
        "calculation": calc_summary,
        "tables_preview": tables_preview,
    }
