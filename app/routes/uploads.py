"""File Upload & Ingestion Endpoints (Streaming Size Guard, Zip-Bomb Check, Threadpool Non-Blocking & Atomic DB)."""
import os
import zipfile
import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from starlette.concurrency import run_in_threadpool

from app.config import MAX_FILE_SIZE_BYTES, MAX_FILE_SIZE_MB
from app.logger import get_logger, increment_metric, make_error_ref
from app.routes.deps import get_current_user
from app.services.archive_guard import ArchiveSafetyError
from app.services.calculation_service import DuplicateUploadError, ingest_upload_atomic
from app.services.column_mapper import map_columns
from app.services.db_service import log_user_activity
from app.services.table_service import process_uploaded_bytes

router = APIRouter(prefix="/uploads", tags=["2. File Upload & Pipeline"])
_log = get_logger("uploads")

ALLOWED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".docx"}
STREAM_CHUNK_BYTES = 64 * 1024  # 64 KB chunks so large uploads never exhaust server RAM


async def _read_upload_stream_bounded(file: UploadFile, request: Request | None = None) -> bytes:
    """Read UploadFile in 64 KB chunks and abort immediately if size exceeds MAX_FILE_SIZE_BYTES."""
    if request is not None:
        cl_header = request.headers.get("content-length")
        if cl_header and cl_header.isdigit() and int(cl_header) > (MAX_FILE_SIZE_BYTES + 1024 * 1024):
            mb = int(cl_header) / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail=f"Upload payload ({mb:.1f} MB) exceeds the {MAX_FILE_SIZE_MB} MB upload limit.",
            )

    buf = bytearray()
    while True:
        chunk = await file.read(STREAM_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_FILE_SIZE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"'{file.filename}' exceeds the {MAX_FILE_SIZE_MB} MB upload limit.",
            )
    return bytes(buf)


async def _parse_upload(
    file: UploadFile,
    current_user: dict | None = None,
    request: Request | None = None,
    allow_gemini: bool = True,
) -> tuple[bytes, dict]:
    filename = (file.filename or "").strip() if file else ""
    if not filename:
        raise HTTPException(
            status_code=400,
            detail="No filename provided. Please select a valid CSV, Excel, or Word file.",
        )

    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        increment_metric("uploads_rejected_total")
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, f"Rejected unsupported file extension '{ext or 'none'}'", "FAILED",
            )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext or 'unknown'}'. Supported formats are CSV (.csv), Excel (.xlsx, .xls), and Word (.docx).",
        )

    try:
        content = await _read_upload_stream_bounded(file, request=request)
    except HTTPException as exc:
        increment_metric("uploads_rejected_total")
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, exc.detail, "FAILED",
            )
        raise

    if not content or not content.strip():
        increment_metric("uploads_rejected_total")
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, "Rejected empty file (0 bytes)", "FAILED",
            )
        raise HTTPException(
            status_code=400,
            detail=f"'{filename}' is empty (0 bytes or blank whitespace). Please upload a file containing activity rows.",
        )

    try:
        parsed = await run_in_threadpool(process_uploaded_bytes, filename, content, allow_gemini)
    except ArchiveSafetyError as err:
        increment_metric("uploads_rejected_total")
        _log.warning("Blocked unsafe archive '%s': %s", filename, err)
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, str(err), "FAILED",
            )
        raise HTTPException(status_code=400, detail=str(err))
    except zipfile.BadZipFile:
        increment_metric("uploads_rejected_total")
        friendly = (
            f"Could not open '{filename}' — the file appears to be corrupted or password-protected. "
            "Please save an unlocked copy and try again."
        )
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, friendly, "FAILED",
            )
        raise HTTPException(status_code=400, detail=friendly)
    except Exception as err:
        increment_metric("uploads_rejected_total")
        err_ref = make_error_ref()
        _log.exception("Failed parsing uploaded file '%s' [%s]", filename, err_ref)
        err_lower = str(err).lower()
        if "encrypted" in err_lower or "password" in err_lower:
            friendly = f"Could not open '{filename}' — the workbook appears to be password-protected or encrypted."
        elif "excel file format" in err_lower or "engine" in err_lower or "not a zip" in err_lower:
            friendly = (
                f"Could not open '{filename}' — the Excel file appears to be corrupted or unreadable. "
                f"Please re-save it as a valid {ext} workbook (Ref: {err_ref})."
            )
        else:
            friendly = (
                f"Could not read '{filename}'. Please verify the file is a valid, uncorrupted "
                f"{ext.upper().lstrip('.')} document (Ref: {err_ref})."
            )
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_ERROR", current_user.get("role"),
                "upload_file", filename, f"{friendly} [{type(err).__name__}]", "FAILED",
            )
        raise HTTPException(status_code=400, detail=friendly)

    if not parsed["has_table"]:
        increment_metric("uploads_rejected_total")
        if current_user:
            await run_in_threadpool(
                log_user_activity,
                current_user["email"], "UPLOAD_REJECTED", current_user.get("role"),
                "upload_file", filename, parsed["message"], "FAILED",
            )
        raise HTTPException(status_code=422, detail=parsed["message"])

    return content, parsed


@router.post("/preview-tables", summary="Step 1: Preview Extracted Tables (Dry Run, No DB Write)")
async def preview_extracted_tables(
    request: Request,
    file: UploadFile = File(...),
    allow_gemini: bool = Query(True, description="Allow PII-redacted Gemini fallback for narrative Word docs"),
    current_user: dict = Depends(get_current_user),
):
    """Run read_tables() and wide-month unpivoting in a threadpool without blocking the API event loop."""
    _, parsed = await _parse_upload(file, current_user, request=request, allow_gemini=allow_gemini)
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
    request: Request,
    file: UploadFile = File(...),
    allow_gemini: bool = Query(True, description="Allow PII-redacted Gemini fallback when local ML < 70%"),
    current_user: dict = Depends(get_current_user),
):
    """Extract tables, run local Scope 3 ML classifier (+ PII-masked Gemini fallback), and preview column mapping."""
    _, parsed = await _parse_upload(file, current_user, request=request, allow_gemini=allow_gemini)
    clf = parsed["classification"]

    def _build_previews():
        table_previews = []
        for t in parsed["tables"]:
            df_t = t["calc_df"]
            t_cat = t["classification"]["categories"]
            primary_cat = t_cat.split(",")[0].strip() if t_cat else "Unknown"
            col_map = map_columns(df_t, primary_cat, allow_gemini=allow_gemini)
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
        return table_previews

    table_previews = await run_in_threadpool(_build_previews)
    return {
        "filename": file.filename,
        "overall_categories": clf["categories"],
        "overall_confidence": clf["confidence"],
        "reason": clf["reason"],
        "tables": table_previews,
    }


@router.post("/ingest", summary="Step 3: Full Atomic Pipeline (Deduplicate, Extract, Classify, Calculate & Review)")
async def ingest_and_calculate_file(
    request: Request,
    file: UploadFile = File(...),
    allow_duplicate: bool = Query(False, description="Set true to explicitly allow re-ingesting an already uploaded file"),
    allow_gemini: bool = Query(True, description="Set false to opt out of sending PII-masked fallback data to Gemini"),
    current_user: dict = Depends(get_current_user),
):
    """Run the complete Scope 3 ingestion pipeline atomically (all-or-nothing) in a worker thread."""
    content, parsed = await _parse_upload(file, current_user, request=request, allow_gemini=allow_gemini)
    df = parsed["primary_df"]
    all_tables = parsed["tables"]
    clf = parsed["classification"]

    total_rows_all = sum(int(t["calc_df"].shape[0]) for t in all_tables)
    combined_cols: list[str] = []
    for t in all_tables:
        for col in t["calc_df"].columns.tolist():
            if col not in combined_cols:
                combined_cols.append(col)

    try:
        batch_id, calc_summary = await run_in_threadpool(
            ingest_upload_atomic,
            file.filename,
            df,
            content,
            current_user["email"],
            clf,
            all_tables,
            total_rows_all,
            combined_cols,
            allow_duplicate,
            allow_gemini,
        )
    except DuplicateUploadError as dup_err:
        await run_in_threadpool(
            log_user_activity,
            current_user["email"],
            "UPLOAD_DUPLICATE_BLOCKED",
            current_user.get("role"),
            "upload_file",
            file.filename,
            str(dup_err),
            "FAILED",
        )
        raise HTTPException(status_code=409, detail=str(dup_err))
    except Exception:
        err_ref = make_error_ref()
        _log.exception("Atomic upload transaction failed for '%s' [%s]", file.filename, err_ref)
        await run_in_threadpool(
            log_user_activity,
            current_user["email"],
            "UPLOAD_ERROR",
            current_user.get("role"),
            "upload_file",
            file.filename,
            f"Transaction rolled back cleanly (Ref: {err_ref})",
            "FAILED",
        )
        raise HTTPException(
            status_code=500,
            detail=f"Could not save '{file.filename}' — no partial data was written (Ref: {err_ref}). Please try again.",
        )

    calc_cnt = calc_summary["calculated_rows"] if calc_summary else 0
    uncalc_cnt = calc_summary["review_rows"] if calc_summary else total_rows_all
    co2_txt = f"{calc_summary['total_co2e_kg']:.4f} kg CO2e" if calc_summary else "0.0000 kg CO2e"
    await run_in_threadpool(
        log_user_activity,
        current_user["email"],
        "UPLOAD_FILE",
        current_user.get("role"),
        "upload_batch",
        str(batch_id),
        (
            f"Uploaded '{file.filename}' (Batch #{batch_id}, Category: {clf['categories']}, "
            f"Calculated: {calc_cnt}/{total_rows_all} rows, Needs Review: {uncalc_cnt}, Total: {co2_txt})"
        ),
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
