import os
import tempfile
from pathlib import Path
import pandas as pd
from app.ml.scope3_classifier import read_tables, classify_table
from app.services.archive_guard import validate_office_archive_safety
from app.services.classifier_service import (
    classify_with_gemini_fallback,
    extract_structured_table_from_text,
    is_gemini_allowed,
)
from app.services.column_mapper import unpivot_wide_monthly_table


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


def _classify_single_table(
    title_text: str,
    raw_df: pd.DataFrame,
    calc_df: pd.DataFrame,
    allow_gemini: bool = True,
) -> dict:
    """Classify one extracted sheet/table via trained ML model first, with PII-masked Gemini fallback if < 70%."""
    ml_out = classify_table(title_text, raw_df)
    if ml_out["decided_by"] == "trained_model" and ml_out["category"] != "Unknown":
        return {
            "categories": ml_out["category"],
            "confidence": ml_out["confidence"],
            "decided_by": "trained_model",
            "reason": (
                f"Trained Scope 3 model classified as '{ml_out['category']}' "
                f"with {ml_out['confidence']:.0%} confidence."
            ),
        }
    if ml_out["decided_by"] == "trained_model" and ml_out["category"] == "Unknown":
        return {
            "categories": "Unknown",
            "confidence": ml_out["confidence"],
            "decided_by": "trained_model",
            "reason": (
                f"Trained Scope 3 model identified non-Scope-3 / out-of-scope document "
                f"({ml_out['confidence']:.0%} confidence)."
            ),
        }

    if not is_gemini_allowed(allow_gemini):
        return {
            "categories": ml_out["category"] or "Unknown",
            "confidence": ml_out["confidence"],
            "decided_by": "trained_model_no_gemini",
            "reason": (
                f"Local ML confidence was {ml_out['confidence']:.0%} ('{ml_out['category'] or 'Unknown'}'); "
                "Gemini AI fallback disabled by privacy setting."
            ),
        }

    try:
        gem = classify_with_gemini_fallback(calc_df, allow_gemini=allow_gemini)
        return {
            "categories": gem["categories"],
            "confidence": gem.get("confidence") or ml_out["confidence"],
            "decided_by": "gemini_fallback",
            "reason": gem["reason"],
        }
    except Exception as err:
        return {
            "categories": ml_out["category"] or "Unknown",
            "confidence": ml_out["confidence"],
            "decided_by": "trained_model_fallback",
            "reason": f"ML model predicted '{ml_out['category']}' ({ml_out['confidence']:.0%}); Gemini fallback unavailable ({type(err).__name__}).",
        }


def process_uploaded_bytes(filename: str, content: bytes, allow_gemini: bool = True) -> dict:
    """Validate archive safety, extract, unpivot (if wide monthly), and classify EVERY sheet/table."""
    ext = Path(filename).suffix.lower()
    if ext not in {".csv", ".xlsx", ".xls", ".docx"}:
        raise ValueError(f"Unsupported file type: {ext}")

    # Zip-bomb & XML DTD/entity protection before touching openpyxl or python-docx
    if ext in {".xlsx", ".docx"}:
        validate_office_archive_safety(content, filename)

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=ext)
    os.close(tmp_fd)
    try:
        with open(tmp_path, "wb") as f:
            f.write(content)

        extracted = read_tables(tmp_path)
        if not extracted:
            if ext == ".docx":
                from docx import Document
                doc = Document(tmp_path)
                paras = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
                if paras and is_gemini_allowed(allow_gemini):
                    gem_ext = extract_structured_table_from_text(paras, allow_gemini=allow_gemini)
                    if gem_ext["rows"]:
                        struct_df = _make_arrow_safe(pd.DataFrame(gem_ext["rows"]))
                        clf = {
                            "categories": gem_ext["categories"],
                            "confidence": gem_ext["confidence"],
                            "decided_by": "gemini_fallback",
                            "reason": gem_ext["reason"],
                        }
                        return {
                            "has_table": True,
                            "primary_title": "Extracted from Narrative Word Document",
                            "primary_df": struct_df,
                            "tables": [{
                                "index": 1,
                                "title": "Extracted Activities",
                                "df": struct_df,
                                "calc_df": struct_df,
                                "was_unpivoted": False,
                                "extracted_by_gemini": True,
                                "gemini_clf_sample_rows": len(struct_df),
                                "classification": clf,
                            }],
                            "classification": clf,
                        }
            return {
                "has_table": False,
                "error_type": "no_table",
                "message": f"No quantifiable Scope 3 activity table or records found in '{filename}'.",
                "tables": [],
            }

        cleaned_tables = []
        for idx, (title_text, tbl) in enumerate(extracted):
            safe_df = _make_arrow_safe(tbl)
            if safe_df.empty:
                cleaned_tables.append({
                    "index": idx + 1,
                    "title": title_text.strip(),
                    "df": safe_df,
                    "calc_df": safe_df,
                    "was_unpivoted": False,
                    "classification": None,
                })
                continue

            calc_df, was_unpivoted = unpivot_wide_monthly_table(safe_df)
            t_clf = _classify_single_table(title_text, safe_df, calc_df, allow_gemini=allow_gemini)
            note_title = title_text.strip()
            if was_unpivoted:
                note_title = f"{note_title} · Unpivoted monthly columns into {len(calc_df)} rows".strip(" ·")

            gem_sample_n = (
                (20 if list(calc_df.columns) == ["document_text"] else 5)
                if t_clf.get("decided_by") == "gemini_fallback"
                else 0
            )
            cleaned_tables.append({
                "index": idx + 1,
                "title": note_title,
                "df": calc_df if was_unpivoted else safe_df,
                "calc_df": calc_df,
                "was_unpivoted": was_unpivoted,
                "extracted_by_gemini": False,
                "gemini_clf_sample_rows": gem_sample_n,
                "classification": t_clf,
            })

        non_empty_tables = [t for t in cleaned_tables if not t["calc_df"].empty]
        if not non_empty_tables:
            first_cols = ", ".join(cleaned_tables[0]["df"].columns) if cleaned_tables else ""
            return {
                "has_table": False,
                "error_type": "headers_only",
                "message": f"'{filename}' contains column headers ({first_cols}) but no data rows.",
                "tables": cleaned_tables,
            }

        primary = max(non_empty_tables, key=lambda item: len(item["calc_df"]) + len(item["calc_df"].columns))

        # Aggregate categories & confidence across ALL non-empty sheets/tables
        agg_cats = []
        confs = []
        deciders = set()
        reasons = []
        for t in non_empty_tables:
            c_info = t["classification"]
            confs.append(float(c_info["confidence"] or 0.0))
            deciders.add(c_info["decided_by"])
            reasons.append(f"Table {t['index']}: {c_info['reason']}" if len(non_empty_tables) > 1 else c_info["reason"])
            for part in [p.strip() for p in c_info["categories"].split(",")]:
                if part in {"Travel", "Commute", "Waste"} and part not in agg_cats:
                    agg_cats.append(part)

        overall_cats = ", ".join(agg_cats) if agg_cats else "Unknown"
        avg_conf = round(sum(confs) / len(confs), 3) if confs else 0.0
        overall_decider = "trained_model" if deciders == {"trained_model"} else "gemini_fallback"

        return {
            "has_table": True,
            "primary_title": primary["title"],
            "primary_df": primary["df"],
            "tables": non_empty_tables,
            "classification": {
                "categories": overall_cats,
                "confidence": avg_conf,
                "decided_by": overall_decider,
                "reason": " | ".join(reasons),
            },
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
