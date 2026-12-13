import os
import tempfile
from pathlib import Path
import pandas as pd
from app.ml.scope3_classifier import read_tables, classify_file
from app.services.classifier_service import classify_with_gemini_fallback


def _dedupe_columns(columns) -> list[str]:
    """Ensure every column header is a non-empty, unique string for safe DataFrame/JSON display."""
    seen = {}
    clean = []
    for idx, col in enumerate(columns):
        name = str(col).strip() if col is not None and str(col).strip() else f"Column {idx + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name} ({seen[name]})"
        else:
            seen[name] = 1
        clean.append(name)
    return clean


def _make_arrow_safe(df: pd.DataFrame) -> pd.DataFrame:
    """Reset index, deduplicate headers, and format cells cleanly (no NaN) for Streamlit & JSON."""
    out = df.reset_index(drop=True).copy()
    out.columns = _dedupe_columns(out.columns)
    for col in out.columns:
        out[col] = out[col].apply(
            lambda v: "" if pd.isna(v) else (v.strftime("%Y-%m-%d") if hasattr(v, "strftime") else str(v).strip())
        )
    return out


def process_uploaded_bytes(filename: str, content: bytes) -> dict:
    """Save uploaded bytes to a temp path, call classifier.read_tables(path) and classify_file(path)."""
    ext = Path(filename).suffix.lower()
    if ext not in {".csv", ".xlsx", ".xls", ".docx"}:
        raise ValueError(f"Unsupported file type: {ext}")

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=ext)
    os.close(tmp_fd)
    try:
        with open(tmp_path, "wb") as f:
            f.write(content)

        # Call mentor's unmodified read_tables(path) from classifier.py
        extracted = read_tables(tmp_path)
        if not extracted:
            return {
                "has_table": False,
                "error_type": "no_table",
                "message": f"No structured data table found in '{filename}'.",
                "tables": [],
            }

        cleaned_tables = []
        for idx, (title_text, tbl) in enumerate(extracted):
            safe_df = _make_arrow_safe(tbl)
            cleaned_tables.append({
                "index": idx + 1,
                "title": title_text.strip(),
                "df": safe_df,
            })

        # Pick largest table as primary (same rule as classifier.py file_to_text)
        primary = max(cleaned_tables, key=lambda item: len(item["df"]) + len(item["df"].columns))

        if primary["df"].empty:
            return {
                "has_table": False,
                "error_type": "headers_only",
                "message": f"'{filename}' contains column headers ({', '.join(primary['df'].columns)}) but no data rows.",
                "tables": cleaned_tables,
            }

        # Run mentor's trained classifier_file(path); fall back to Gemini if low confidence
        ml_out = classify_file(tmp_path)
        if ml_out["decided_by"] == "trained_model" and ml_out["category"] != "Unknown":
            classification = {
                "categories": ml_out["category"],
                "confidence": ml_out["confidence"],
                "decided_by": "trained_model",
                "reason": (
                    f"Trained Scope 3 model classified as '{ml_out['category']}' "
                    f"with {ml_out['confidence']:.0%} confidence."
                ),
            }
        elif ml_out["decided_by"] == "trained_model" and ml_out["category"] == "Unknown":
            classification = {
                "categories": "Unknown",
                "confidence": ml_out["confidence"],
                "decided_by": "trained_model",
                "reason": (
                    f"Trained Scope 3 model identified non-Scope-3 / out-of-scope document "
                    f"({ml_out['confidence']:.0%} confidence)."
                ),
            }
        else:
            gem = classify_with_gemini_fallback(primary["df"])
            classification = {
                "categories": gem["categories"],
                "confidence": ml_out["confidence"],
                "decided_by": "gemini_fallback",
                "reason": gem["reason"],
            }

        return {
            "has_table": True,
            "primary_title": primary["title"],
            "primary_df": primary["df"],
            "tables": cleaned_tables,
            "classification": classification,
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
