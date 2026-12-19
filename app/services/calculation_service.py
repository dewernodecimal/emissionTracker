"""Deterministic Factor Lookup, Emissions Calculation, and Review List Routing.

Handles:
1. Multi-sheet Excel & multi-table Word files (calculates every sheet/table)
2. Primary & companion hotel_stay nights on Travel trips
3. Commute survey multipliers (one_way_km x 2 round-trip x days_per_week)
4. Unpivoted wide monthly summary tables
5. Deterministic UNIT_MASTER & Factor Master lookup + Review List routing
"""
import hashlib
import json
import re
import pandas as pd
from app.database import get_connection
from app.logger import increment_metric
from app.services.classifier_service import is_gemini_allowed, resolve_unmapped_rows_with_gemini
from app.services.column_mapper import map_columns
from app.services.db_service import find_duplicate_batch_by_hash, insert_upload_batch_in_tx
from app.services.unit_converter import convert_unit_with_meta, clean_date


class DuplicateUploadError(ValueError):
    """Raised when an uploaded file's SHA-256 hash matches an already ingested batch."""

    def __init__(self, existing_batch: dict):
        self.existing_batch = existing_batch
        super().__init__(
            f"Duplicate file detected: identical content was already uploaded in Batch "
            f"#{existing_batch['batch_id']} ('{existing_batch['filename']}')."
        )

CATEGORY_TO_SCOPE = {"Waste": 5, "Travel": 6, "Commute": 7}
DISTANCE_UNITS = {"km", "passenger-km"}


def _infer_row_category(default_cat: str, raw_type: str, raw_sub: str, row_dict: dict = None) -> str:
    """Allow mixed-category sheets to route individual rows accurately."""
    if row_dict:
        for k, v in row_dict.items():
            if k.strip().lower() in {"category", "scope category", "scope 3 category"}:
                c_low = str(v).strip().lower()
                if "waste" in c_low or "cat 5" in c_low or "category 5" in c_low:
                    return "Waste"
                if "travel" in c_low or "cat 6" in c_low or "category 6" in c_low:
                    return "Travel"
                if "commut" in c_low or "cat 7" in c_low or "category 7" in c_low:
                    return "Commute"

    txt = f"{raw_type} {raw_sub}".lower()
    if any(w in txt for w in ("landfill", "compost", "recycl", "inciner", "garbage", "trash", "waste", "msw", "tsdf", "co-processing")):
        return "Waste"
    if any(w in txt for w in ("commute", "local train", "suburban", "commuter rail", "drive alone", "shuttle", "wfh", "work from home", "metro", "carpool", "two wheeler", "2-wheeler", "auto-rickshaw", "auto rickshaw")):
        return "Commute"
    if default_cat == "Commute" and "train" in txt:
        return "Commute"
    if any(w in txt for w in ("flight", "vimaan", "hawai", "indigo", "air india", "vistara", "spicejet", "akasa", "hotel", "lodging", "pnr", "room night", "train", "rail", "rental car")):
        return "Travel"
    if default_cat in CATEGORY_TO_SCOPE:
        return default_cat
    for part in [p.strip() for p in str(default_cat).split(",")]:
        if part in CATEGORY_TO_SCOPE:
            return part
    return "Unknown"


def _location_to_hotel_key(blob: str) -> str | None:
    if any(w in blob for w in ("india", "mumbai", "pune", "delhi", "chennai", "bengaluru", "bangalore", "hyderabad", "kolkata", "bom", "del", "maa", "blr")):
        return "hotel_stay_india"
    if any(w in blob for w in ("singapore", " sin ")):
        return "hotel_stay_singapore"
    if any(w in blob for w in ("london", "lhr", "united kingdom", "manchester", "edinburgh")) or re.search(r"\buk\b", blob):
        return "hotel_stay_uk"
    if any(w in blob for w in ("united states", "new york", "chicago", "san francisco", "boston", "jfk", "lax")) or re.search(r"\busa?\b", blob):
        return "hotel_stay_us"
    return None


def _resolve_hotel_key(row_dict: dict | None) -> str:
    """Resolve country-specific UK DEFRA 2024 hotel_stay factor prioritizing destination columns over origin."""
    if not row_dict:
        return "hotel_stay"
    dest_cols = {"to", "destination", "dest", "city", "country", "hotel city", "property", "venue city", "location"}
    dest_blob = " ".join(
        str(v).lower() for k, v in row_dict.items()
        if v and str(k).strip().lower() in dest_cols
    )
    if dest_blob:
        matched = _location_to_hotel_key(dest_blob)
        if matched:
            return matched
    origin_cols = {"from", "origin", "source", "departure"}
    non_origin_blob = " ".join(
        str(v).lower() for k, v in row_dict.items()
        if v and str(k).strip().lower() not in origin_cols
    )
    matched = _location_to_hotel_key(non_origin_blob)
    if matched:
        return matched
    full_blob = " ".join(str(v).lower() for v in row_dict.values() if v)
    return _location_to_hotel_key(full_blob) or "hotel_stay"


def normalize_activity_key(
    category: str,
    raw_type: str,
    raw_subtype: str,
    std_val: float | None,
    std_unit: str | None,
    mapped_type_col: str = "",
    row_dict: dict | None = None,
) -> tuple[str | None, str | None]:
    """Deterministically resolve raw row strings to an emission_factors.activity_type join key."""
    t_low = str(raw_type or "").strip().lower()
    s_low = str(raw_subtype or "").strip().lower()
    combined = f"{t_low} {s_low}".strip()
    col_low = str(mapped_type_col or "").strip().lower().replace("_", " ")

    if not combined and col_low not in {
        "airline", "airline code", "carrier", "carrier cd", "flight no", "flight number", "outbound flight",
        "cab", "cab regn", "cab reg", "cab no", "cab number", "trip kind",
        "shuttle no", "route name", "route",
        "wet input kg", "garbage lifted (tons)", "total (kg)",
    }:
        return None, "Missing activity type / mode"

    # ── Category 5: Waste Generated in Operations ──
    if category == "Waste":
        is_numeric_garbage_col = (
            not combined
            or all(re.fullmatch(r"[+-]?\d+(?:\.\d+)?", tok) for tok in combined.split())
        )
        if is_numeric_garbage_col:
            if "wet input" in col_low or "garden trimmings" in col_low or "compost" in col_low:
                return "compost_food", None
            if "garbage" in col_low or "landfill" in col_low:
                return "landfill_mixed", None
            if col_low == "total (kg)" and row_dict and any(
                "cbwtf" in k.lower() or "yellow bag" in k.lower() for k in row_dict
            ):
                return "incineration", None
        if any(k in combined for k in ("anaerobic", "biogas", "digester", "digestion")):
            return "anaerobic_digestion_food", None
        if any(k in combined for k in ("compost", "vermicompost", "windrow", "biobin")):
            if any(y in combined for y in ("yard", "garden", "grass", "leaves", "leaf", "branch", "trimming")):
                return "compost_yard", None
            if "mixed" in combined and "food" not in combined:
                return "compost_mixed_organics", None
            return "compost_food", None
        if any(k in combined for k in ("inciner", "autoclave", "energy recovery", "burn", "combust", "co-processing", "co processing", "cbwtf", "biomedical", "bio-medical")):
            if any(p in combined for p in ("plastic", "hdpe", "ldpe", "pet", "pvc", "poly")):
                return "incineration_plastics", None
            return "incineration", None
        if any(k in combined for k in ("recycl", "shred", "pulp", "mrf", "reprocess", "scrap", "epr", "tetrapak", "cullet", "itew")):
            if any(f in combined for f in ("food", "kitchen", "canteen")) and "recycl" in combined:
                return None, f"Invalid disposal route 'Recycled' for food waste ('{combined}') — food waste cannot be recycled"
            if any(c in combined for c in ("cardboard", "carton", "corrugated", "occ")):
                return "recycling_cardboard", None
            if any(p in combined for p in ("paper", "newspaper", "magazine", "office paper", "tetrapak")):
                return "recycling_paper", None
            if any(m in combined for m in ("metal", "aluminum", "aluminium", "steel", "copper", "can", "iron", "brass", "ms scrap")):
                return "recycling_metals", None
            if any(p in combined for p in ("plastic", "hdpe", "pet", "pp", "ldpe", "pvc", "packaging plastic")):
                return "recycling_plastics", None
            if "glass" in combined:
                return "recycling_glass", None
            if any(e in combined for e in ("e-waste", "ewaste", "electronic", "device", "monitor", "cpu", "computer", "laptop", "printer", "weee", "itew", "battery", "ups")):
                return "recycling_ewaste", None
            return "recycling_mixed", None
        if any(k in combined for k in ("landfill", "tsdf", "dump", "municipal landfill", "black bag", "disposed", "c&d", "debris", "sludge")):
            if "no recovery" in combined or "without lfg" in combined:
                return "warm_landfill_msw_no_recovery", None
            if "flaring" in combined or "flare" in combined:
                return "warm_landfill_msw_flaring", None
            if "lfg" in combined and "energy" in combined:
                return "warm_landfill_msw_energy_recovery", None
            if any(p in combined for p in ("paper", "cardboard", "carton", "corrugated")):
                return "landfill_paper", None
            if any(f in combined for f in ("food", "kitchen", "canteen", "organic")):
                return "landfill_food", None
            if any(y in combined for y in ("yard", "garden", "grass", "leaves", "branch")):
                return "landfill_yard", None
            if any(w in combined for w in ("wood", "lumber", "timber")):
                return "warm_landfill_wood", None
            if any(p in combined for p in ("plastic", "hdpe", "ldpe", "pet", "pp", "pvc")):
                return "landfill_plastics", None
            if any(e in combined for e in ("e-waste", "ewaste", "electronic", "device", "monitor", "cpu", "weee")):
                return "landfill_ewaste", None
            if any(c in combined for c in ("concrete", "brick", "drywall", "asphalt", "construction", "inert", "rubble", "debris")):
                return "landfill_construction", None
            return "landfill_mixed", None

        # Stream/facility defaults when disposal method is omitted or uses a local facility label (e.g. 'Ward processing unit', Dry Waste Centre)
        if not s_low or any(w in s_low for w in ("ward processing", "processing unit", "na", "n/a")):
            if any(k in t_low for k in ("kitchen", "food", "organic", "wet")):
                return "compost_food", None
            if any(k in t_low for k in ("garden", "yard", "cuttings", "leaves", "grass")):
                return "compost_yard", None
            if any(c in t_low for c in ("cardboard", "carton", "corrugated")):
                return "recycling_cardboard", None
            if any(p in t_low for p in ("paper", "newspaper", "magazine")):
                return "recycling_paper", None
            if any(p in t_low for p in ("hdpe", "ldpe", "pet", "pp", "pvc", "plastic", "tetrapak")):
                return "recycling_plastics", None
            if any(m in t_low for m in ("metal", "aluminum", "aluminium", "steel", "copper", "scrap")):
                return "recycling_metals", None
            if "glass" in t_low:
                return "recycling_glass", None
            if any(e in t_low for e in ("e-waste", "ewaste", "printer", "laptop", "desktop", "monitor", "server", "it ")):
                return "recycling_ewaste", None
            if any(k in t_low for k in ("dry garbage", "dry waste", "textile", "clothing")):
                return "recycling_mixed", None
            if any(k in t_low for k in ("sanitary", "biomedical", "bio-medical", "medical")):
                return "incineration", None
            if any(k in t_low for k in ("mixed garbage", "msw", "general", "municipal")):
                return "landfill_mixed", None
        if any(e in t_low for e in ("printer", "networking", "personal computer", "laptop", "desktop", "server", "crt", "monitor", "ups", "battery")) or "itew" in combined:
            return "recycling_ewaste", None
        if any(w in t_low for w in ("wooden pallet", "wood pallet")):
            return "warm_landfill_wood", None
        if "ms scrap" in t_low:
            return "recycling_metals", None
        if "energy from waste" in s_low or "efw" in s_low:
            return "incineration", None
        return None, f"No matching waste disposal factor for '{combined or 'unspecified'}'"

    # ── Category 6: Business Travel ──
    if category == "Travel":
        if std_unit == "room-night" or any(k in combined for k in ("hotel", "lodging", "accommodation", "room night")):
            return _resolve_hotel_key(row_dict), None

        is_ground_mode = t_low in {"taxi", "cab", "uber", "ola", "car", "rental car", "train", "rail", "bus", "coach", "auto", "bike", "own bike"}
        is_flight = not is_ground_mode and (
            any(k in combined for k in (
                "flight", "air travel", "airline", "air india", "vimaan", "hawai", "aeroplane", "airplane",
                "indigo", "vistara", "spicejet", "akasa",
                "emirates", "lufthansa", "qatar", "british airways", "united", "delta",
            ))
            or bool(re.search(r"\bair\b", combined))
            or bool(re.search(r"\b[a-z0-9]{2}\s*-\s*\d{2,4}\b", t_low))
            or col_low in {"airline", "airline code", "carrier", "carrier cd", "flight no", "flight number", "outbound flight"}
        )
        if is_flight:
            dist = std_val or 0.0
            if "business class" in combined or s_low in {"j", "c", "business"}:
                return ("flight_short_business", None) if dist < 3700 else ("flight_long_business", None)
            # EPA Hub 2025 Table 10 thresholds: <300 mi (483 km), 300-2300 mi (483-3700 km), >=2300 mi (3700 km)
            if dist < 483:
                return "flight_short", None
            if dist <= 3700:
                return "flight_medium", None
            return "flight_long", None

        if any(k in combined for k in ("eurostar", "international rail")):
            return "rail_international", None
        if any(k in combined for k in ("train", "rail", "irctc", "express", "vande bharat", "shatabdi")):
            return "rail", None

        if any(k in combined for k in ("cab", "taxi", "uber", "ola")):
            return "taxi", None
        if "auto" in combined:
            return "auto_rickshaw", None
        if any(k in combined for k in ("own bike", "two-wheeler", "two wheeler", "2-wheeler", "scooter", "motorcycle", "motorbike")):
            return "two_wheeler", None
        if any(k in combined for k in ("bus", "coach", "seater", "sleeper", "volvo")) or col_low == "seat type":
            return "travel_bus_coach", None
        if any(k in combined for k in ("suv", "pickup", "light truck", "minivan", "innova")):
            return "light_duty_truck_suv", None
        if any(k in combined for k in ("car", "rental", "sedan", "hatchback", "dzire", "etios", "swift", "own car")):
            return "rental_car", None

        return None, f"No matching travel factor for '{raw_type or raw_subtype}'"

    # ── Category 7: Employee Commuting ──
    if category == "Commute":
        if std_unit == "hour" and any(k in combined for k in ("wfh", "work from home", "homeworking", "remote")):
            return "homeworking", None
        if any(k in combined for k in ("2-wheeler", "2 wheeler", "two-wheeler", "two wheeler", "motorcycle", "motorbike", "scooter", "moped", "activa")):
            return "two_wheeler", None
        if any(k in combined for k in ("bicycle", "cycle", "walk", "wfh", "work from home")) or (
            "bike" in combined and "motorbike" not in combined
        ):
            return "bike", None
        if any(k in combined for k in ("tram", "light rail")):
            return "light_rail_tram", None
        if any(k in combined for k in ("train", "local train", "suburban", "commuter rail")):
            return "commuter_rail", None
        if any(k in combined for k in ("metro", "subway", "underground", "tube")):
            return "metro", None
        if any(k in combined for k in ("bus", "shuttle", "bmtc", "best", "dtc")) or col_low in {"shuttle no", "route name", "route"}:
            return "bus", None
        if any(k in combined for k in ("auto", "rickshaw")):
            return "auto_rickshaw", None
        if any(k in combined for k in ("phev", "plug-in", "plugin")):
            return "car_phev", None
        if any(k in combined for k in ("ev", "electric", "bev")) or t_low == "ev":
            return "car_ev", None
        if "hybrid" in combined:
            return "car_hybrid", None
        if "cng" in combined:
            return "car_cng", None
        if "lpg" in combined:
            return "car_lpg", None
        if "diesel" in combined:
            return "car_diesel", None
        if any(k in combined for k in ("petrol", "gasoline")):
            return "car_petrol", None
        if col_low == "opted for company transport":
            if t_low == "yes":
                return "bus", None
            if t_low == "no":
                return "bike", None
        if any(k in combined for k in ("car", "cab", "taxi", "hatchback", "sedan", "carpool", "drive alone", "pickup", "drop")) or col_low in {
            "cab", "cab regn", "cab reg", "cab no", "cab number", "trip kind"
        }:
            return "car_unknown", None

        return None, f"No matching commute factor for '{raw_type or raw_subtype}'"

    return None, "File category is Unknown — cannot match Scope 3 factor"


def _load_factor_master(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT ef.factor_id, ef.scope_category, ef.activity_type, ef.unit,
                   ef.co2e_factor, ds.source_name, ds.version_year
            FROM emission_factors ef
            JOIN data_sources ds ON ef.source_id = ds.id;
            """
        )
        rows = cur.fetchall()
    return {
        str(r[2]): {
            "factor_id": int(r[0]),
            "scope_category": int(r[1]),
            "unit": str(r[3]),
            "co2e_factor": float(r[4]),
            "source_name": str(r[5]),
            "version_year": int(r[6]) if r[6] is not None else None,
        }
        for r in rows
    }


def _units_compatible(std_unit: str, factor_unit: str) -> bool:
    if std_unit == factor_unit:
        return True
    if std_unit in DISTANCE_UNITS and factor_unit in DISTANCE_UNITS:
        return True
    return False


def _parse_positive_number(val_str: str) -> float | None:
    if not val_str:
        return None
    m = re.search(r"([+-]?\d[\d,]*(?:\.\d+)?)", str(val_str).strip())
    if not m:
        return None
    try:
        num = float(m.group(1).replace(",", ""))
        return num if num > 0 else None
    except ValueError:
        return None


_SUBTOTAL_ROW_RE = re.compile(r"^(?:grand\s+total|sub\s*-?\s*total|total)$|\b(?:total|subtotal|sub-total)$", re.IGNORECASE)


def _is_subtotal_row(raw_type: str, row_dict: dict) -> bool:
    """Detect pivot export summary/subtotal rows (e.g., 'Flight Total', 'Train Total', 'Grand Total')."""
    if raw_type and _SUBTOTAL_ROW_RE.search(str(raw_type).strip()):
        return True
    for k, v in list(row_dict.items())[:2]:
        val = str(v or "").strip()
        if val and _SUBTOTAL_ROW_RE.search(val):
            return True
    return False


def _prepare_activity_record(
    factor_master: dict,
    batch_id: int,
    scope_num: int | None,
    confidence_score: float,
    norm_key: str | None,
    fallback_label: str,
    std_val: float | None,
    std_unit: str | None,
    unit_err: str | None,
    key_err: str | None,
    iso_date: str | None,
    dept: str | None,
    emp: str | None,
    payload_dict: dict,
    math_column: str | None = None,
    pre_formula_note: str | None = None,
    sent_to_gemini: bool = False,
    original_unit: str | None = None,
    filename: str | None = None,
    ingested_by_user: str | None = None,
) -> dict:
    """Build normalized DB tuples + audit dict without hitting PostgreSQL (enables fast bulk inserts)."""
    factor_info = factor_master.get(norm_key) if norm_key else None
    review_reason = None

    if unit_err:
        review_reason = unit_err
    elif key_err or not factor_info:
        review_reason = key_err or f"No factor in Factor Master for '{norm_key}'"
    elif not _units_compatible(std_unit, factor_info["unit"]):
        review_reason = f"Unit mismatch: row is '{std_unit}' but '{norm_key}' requires '{factor_info['unit']}'"

    status = "calculated" if review_reason is None else "needs_review"
    act_type_to_save = norm_key or (fallback_label or "unmapped_activity")

    co2_kg = None
    co2_tonnes = None
    factor_display = "— (Not Calculated)"
    if status == "calculated" and factor_info is not None and std_val is not None:
        co2_kg = round(std_val * factor_info["co2e_factor"], 4)
        co2_tonnes = round(co2_kg / 1000.0, 6)
        fac_val = factor_info["co2e_factor"]
        fac_unit = factor_info["unit"]
        src_lbl = factor_info.get("source_name", "")
        yr_lbl = factor_info.get("version_year")
        src_tag = f" [{src_lbl} {yr_lbl}]" if src_lbl and yr_lbl else (f" [{src_lbl}]" if src_lbl else "")
        factor_display = f"#{factor_info['factor_id']} · {norm_key} ({fac_val:.6f} kg/{fac_unit}){src_tag}"
        if pre_formula_note:
            calc_formula = f"{pre_formula_note} -> {std_val:g} {std_unit} × {fac_val:.6f} kg/{fac_unit} = {co2_kg:,.4f} kg CO2e"
        else:
            calc_formula = f"{std_val:g} {std_unit} × {fac_val:.6f} kg/{fac_unit} = {co2_kg:,.4f} kg CO2e"
    else:
        calc_formula = f"Not calculated — {review_reason}"

    orig_u_final = original_unit or std_unit or "—"
    resolved_scope = factor_info["scope_category"] if factor_info else scope_num
    is_calc = status == "calculated" and factor_info is not None and co2_kg is not None

    return {
        "is_calc": is_calc,
        "co2_kg": float(co2_kg) if co2_kg is not None else 0.0,
        "factor_id": factor_info["factor_id"] if is_calc else None,
        "sa_tuple": (
            batch_id,
            resolved_scope,
            float(confidence_score or 0.0),
            status,
            act_type_to_save,
            iso_date,
            dept,
            emp,
            json.dumps(payload_dict),
            orig_u_final,
            std_val,
            std_unit,
            math_column,
            calc_formula,
            bool(sent_to_gemini),
            review_reason,
        ),
        "ce_partial": (factor_info["factor_id"], co2_kg, co2_tonnes) if is_calc else None,
        "co_partial": (
            batch_id,
            filename,
            ingested_by_user,
            resolved_scope,
            status,
            fallback_label or act_type_to_save,
            act_type_to_save,
            math_column or "—",
            orig_u_final,
            std_val,
            std_unit,
            factor_info["factor_id"] if is_calc else None,
            factor_info["co2e_factor"] if is_calc else None,
            factor_info["unit"] if is_calc else None,
            factor_display,
            calc_formula,
            co2_kg,
            co2_tonnes,
            bool(sent_to_gemini),
            review_reason,
            iso_date,
            dept,
            emp,
        ),
        "record_summary": {
            "status": status,
            "scope_category": resolved_scope,
            "activity_type": act_type_to_save,
            "raw_activity": fallback_label or act_type_to_save,
            "employee_or_entity": emp,
            "math_column": math_column or "—",
            "original_unit": orig_u_final,
            "standard_value": float(std_val) if std_val is not None else None,
            "standard_unit": std_unit,
            "factor_id": factor_info["factor_id"] if is_calc else None,
            "co2e_factor": factor_info["co2e_factor"] if is_calc else None,
            "factor_unit": factor_info["unit"] if is_calc else None,
            "factor_used": factor_display,
            "calculation_formula": calc_formula,
            "total_co2e_kg": float(co2_kg) if co2_kg is not None else None,
            "sent_to_gemini": bool(sent_to_gemini),
            "review_reason": review_reason,
        },
    }


def _flush_prepared_records(cur, prepared_items: list[dict]) -> tuple[int, int, float, int, list[dict]]:
    """Flush prepared activities using fast bulk execute_values on real psycopg2 cursors,
    with safe per-row fallback for offline StubCursor harnesses.
    """
    if not prepared_items:
        return 0, 0, 0.0, 0, []

    is_real_pg = hasattr(cur, "connection") and cur.connection is not None and hasattr(cur, "fetchall")
    calc_rows = 0
    rev_rows = 0
    co2_sum = 0.0
    gemini_count = 0
    output_records = []

    if is_real_pg and len(prepared_items) > 1:
        from psycopg2.extras import execute_values

        sa_rows = [item["sa_tuple"] for item in prepared_items]
        returned_ids = execute_values(
            cur,
            """
            INSERT INTO standardized_activities
                (batch_id, detected_category, confidence_score, status, activity_type,
                 date_occurred, department, employee_or_entity, raw_payload,
                 original_unit, standard_value, standard_unit, math_column,
                 calculation_formula, sent_to_gemini, review_reason)
            VALUES %s
            RETURNING activity_id;
            """,
            sa_rows,
            template="(%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)",
            page_size=1000,
            fetch=True,
        )
        ce_rows = []
        co_rows = []
        for item, id_row in zip(prepared_items, returned_ids):
            act_id = int(id_row[0])
            rec = item["record_summary"]
            rec["activity_id"] = act_id
            output_records.append(rec)
            if rec["sent_to_gemini"]:
                gemini_count += 1
            if item["is_calc"] and item["ce_partial"] is not None:
                calc_rows += 1
                co2_sum += item["co2_kg"]
                ce_rows.append((act_id, *item["ce_partial"]))
            else:
                rev_rows += 1
            co_rows.append((act_id, *item["co_partial"]))

        if ce_rows:
            execute_values(
                cur,
                """
                INSERT INTO calculated_emissions
                    (activity_id, factor_id, total_co2e_kg, total_co2e_tonnes)
                VALUES %s;
                """,
                ce_rows,
                page_size=1000,
            )
        execute_values(
            cur,
            """
            INSERT INTO calculated_outcomes (
                activity_id, batch_id, filename, ingested_by_user, scope_category,
                status, raw_activity, activity_type, math_column, original_unit,
                standard_value, standard_unit, factor_id, co2e_factor, factor_unit,
                factor_used, calculation_formula, total_co2e_kg, total_co2e_tonnes,
                sent_to_gemini, uncalculated_reason, date_occurred, department, employee_or_entity
            )
            VALUES %s;
            """,
            co_rows,
            page_size=1000,
        )
        return calc_rows, rev_rows, co2_sum, gemini_count, output_records

    # Single-row fallback (compatible with StubCursor in offline test harnesses)
    for item in prepared_items:
        cur.execute(
            """
            INSERT INTO standardized_activities
                (batch_id, detected_category, confidence_score, status, activity_type,
                 date_occurred, department, employee_or_entity, raw_payload,
                 original_unit, standard_value, standard_unit, math_column,
                 calculation_formula, sent_to_gemini, review_reason)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s)
            RETURNING activity_id;
            """,
            item["sa_tuple"],
        )
        act_id = int(cur.fetchone()[0])
        rec = item["record_summary"]
        rec["activity_id"] = act_id
        output_records.append(rec)
        if rec["sent_to_gemini"]:
            gemini_count += 1
        if item["is_calc"] and item["ce_partial"] is not None:
            cur.execute(
                """
                INSERT INTO calculated_emissions
                    (activity_id, factor_id, total_co2e_kg, total_co2e_tonnes)
                VALUES (%s, %s, %s, %s);
                """,
                (act_id, *item["ce_partial"]),
            )
            calc_rows += 1
            co2_sum += item["co2_kg"]
        else:
            rev_rows += 1
        cur.execute(
            """
            INSERT INTO calculated_outcomes (
                activity_id, batch_id, filename, ingested_by_user, scope_category,
                status, raw_activity, activity_type, math_column, original_unit,
                standard_value, standard_unit, factor_id, co2e_factor, factor_unit,
                factor_used, calculation_formula, total_co2e_kg, total_co2e_tonnes,
                sent_to_gemini, uncalculated_reason, date_occurred, department, employee_or_entity
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
            """,
            (act_id, *item["co_partial"]),
        )
    return calc_rows, rev_rows, co2_sum, gemini_count, output_records


def _describe_math_basis(
    mapping: dict,
    header_unit_hint: str,
    is_one_way: bool,
    category: str,
    mapped_by: str = "fuzzy_match",
) -> dict:
    """Summarize exactly which spreadsheet columns drive the emissions calculation."""
    val_col = mapping.get("activity_value")
    nights_col = mapping.get("hotel_nights")
    days_col = mapping.get("days_per_week")
    type_col = mapping.get("activity_type")
    sub_col = mapping.get("subtype_or_disposal")
    unit_col = mapping.get("unit")

    math_parts = []
    if val_col:
        part = f"{val_col} (×2 round-trip)" if (is_one_way and "Commute" in str(category)) else val_col
        if days_col and "Commute" in str(category):
            part = f"{part} × {days_col}"
        math_parts.append(part)
    if nights_col:
        math_parts.append(f"{nights_col} (hotel room-nights)")

    act_parts = [c for c in (type_col, sub_col) if c]
    if unit_col:
        unit_basis = f"Column '{unit_col}'"
    elif header_unit_hint:
        unit_basis = f"Header unit '{header_unit_hint}' (from '{val_col}')"
    elif nights_col and not val_col:
        unit_basis = "room-night (lodging nights)"
    else:
        unit_basis = "Inline value unit / category base unit"

    return {
        "math_columns_summary": " + ".join(math_parts) if math_parts else "No numeric quantity column detected",
        "activity_columns_summary": " + ".join(act_parts) if act_parts else (val_col or "None"),
        "unit_source_summary": unit_basis,
        "mapped_by": mapped_by,
        "quantity_column": val_col,
        "hotel_nights_column": nights_col,
        "days_per_week_column": days_col,
        "activity_type_column": type_col,
        "subtype_column": sub_col,
        "unit_column": unit_col,
    }


def _process_single_dataframe(
    cur,
    factor_master: dict,
    batch_id: int,
    df: pd.DataFrame,
    detected_category: str,
    confidence_score: float,
    extracted_by_gemini: bool = False,
    gemini_clf_sample_rows: int = 0,
    filename: str = None,
    ingested_by_user: str = None,
    allow_gemini: bool = True,
) -> dict:
    primary_cat = detected_category.split(",")[0].strip() if detected_category else "Unknown"
    col_map_info = map_columns(df, primary_cat, allow_gemini=allow_gemini)
    mapping = col_map_info["mapping"]
    header_unit_hint = col_map_info["header_unit_hint"]
    is_one_way = col_map_info["is_one_way_distance"]
    math_basis = _describe_math_basis(
        mapping, header_unit_hint, is_one_way, detected_category, col_map_info["mapped_by"]
    )

    # First pass: stage parsed rows and identify any valid-quantity rows needing Gemini activity resolution
    staged_rows = []
    unmapped_for_gemini = []

    valid_keys_by_cat = {"Waste": [], "Travel": [], "Commute": []}
    sc_to_cat = {5: "Waste", 6: "Travel", 7: "Commute"}
    for k_name, f_meta in factor_master.items():
        c_lbl = sc_to_cat.get(f_meta["scope_category"])
        if c_lbl:
            valid_keys_by_cat[c_lbl].append(f"{k_name} ({f_meta['unit']})")
    raw_valid_keys = {
        c_lbl: [k for k, m in factor_master.items() if sc_to_cat.get(m["scope_category"]) == c_lbl]
        for c_lbl in ("Waste", "Travel", "Commute")
    }

    for _, row in df.iterrows():
        row_dict = {str(k): ("" if pd.isna(v) else str(v)) for k, v in row.to_dict().items()}
        if not any(v.strip() for v in row_dict.values()):
            continue

        # Record-level Gemini flag: True when the row itself was extracted from narrative prose by Gemini
        # or when this specific row required Gemini fallback to resolve an unrecognized activity description.
        base_gemini_used = bool(extracted_by_gemini)

        raw_type = row_dict.get(mapping["activity_type"], "") if mapping["activity_type"] else ""
        raw_sub = row_dict.get(mapping["subtype_or_disposal"], "") if mapping["subtype_or_disposal"] else ""
        raw_val = row_dict.get(mapping["activity_value"], "") if mapping["activity_value"] else ""
        raw_nights = row_dict.get(mapping["hotel_nights"], "") if mapping["hotel_nights"] else ""
        raw_days = row_dict.get(mapping["days_per_week"], "") if mapping["days_per_week"] else ""
        raw_unit = row_dict.get(mapping["unit"], "") if mapping["unit"] else ""
        raw_date = row_dict.get(mapping["date_occurred"], "") if mapping["date_occurred"] else ""
        raw_dept = (row_dict.get(mapping["department"], "") if mapping["department"] else "").strip() or None
        raw_emp = (row_dict.get(mapping["employee_or_entity"], "") if mapping["employee_or_entity"] else "").strip() or None

        if _is_subtotal_row(raw_type, row_dict):
            staged_rows.append({
                "kind": "subtotal",
                "scope_num": CATEGORY_TO_SCOPE.get(_infer_row_category(detected_category, raw_type, raw_sub, row_dict)),
                "norm_key": None,
                "fallback_label": raw_type.strip() or "Subtotal Row",
                "std_val": None,
                "std_unit": None,
                "orig_unit": None,
                "unit_err": None,
                "key_err": "Summary / subtotal row excluded to prevent double-counting",
                "iso_date": clean_date(raw_date),
                "dept": raw_dept,
                "emp": raw_emp,
                "payload": row_dict,
                "math_col": mapping["activity_value"] or "—",
                "pre_note": None,
                "sent_to_gemini": False,
            })
            continue

        row_cat = _infer_row_category(detected_category, raw_type, raw_sub, row_dict)
        scope_num = CATEGORY_TO_SCOPE.get(row_cat)
        iso_date = clean_date(raw_date)

        is_pure_hotel_row = (
            row_cat == "Travel"
            and (
                any(k in f"{raw_type} {raw_sub}".lower() for k in ("hotel", "lodging", "accommodation", "room night"))
                or (mapping["activity_value"] is None and mapping["hotel_nights"] is not None)
            )
        )

        if is_pure_hotel_row:
            use_nights_col = bool(str(raw_nights).strip())
            nights_input = raw_nights if use_nights_col else raw_val
            hotel_math_col = (mapping["hotel_nights"] if use_nights_col else mapping["activity_value"]) or "Hotel Nights"
            std_val, std_unit, orig_unit, unit_err = convert_unit_with_meta(
                nights_input, "room-night", "room-night", "Travel"
            )
            hotel_key = _resolve_hotel_key(row_dict)
            staged_rows.append({
                "kind": "pure_hotel",
                "scope_num": 6,
                "norm_key": hotel_key,
                "fallback_label": raw_type.strip() or hotel_key,
                "std_val": std_val,
                "std_unit": std_unit,
                "orig_unit": orig_unit,
                "unit_err": unit_err,
                "key_err": None,
                "iso_date": iso_date,
                "dept": raw_dept,
                "emp": raw_emp,
                "payload": row_dict,
                "math_col": hotel_math_col,
                "pre_note": None,
                "sent_to_gemini": base_gemini_used,
            })
            continue

        std_val, std_unit, orig_unit, unit_err = convert_unit_with_meta(
            raw_val, raw_unit, header_unit_hint, row_cat
        )

        val_col_name = mapping["activity_value"] or "Unmapped Quantity Column"
        math_col_used = val_col_name
        pre_note = None

        # Detect unit conversion or slab midpoint note (e.g. "100 miles" or "15-20 km")
        if std_val is not None and unit_err is None:
            raw_val_clean = str(raw_val).strip()
            raw_num_m = re.search(r"([+-]?\d[\d,]*(?:\.\d+)?)", raw_val_clean)
            if raw_num_m:
                try:
                    orig_num = float(raw_num_m.group(1).replace(",", ""))
                    if abs(orig_num - std_val) > 1e-3:
                        if re.search(r"[A-Za-z]", raw_val_clean) or re.search(r"\d\s*[-–]\s*\d", raw_val_clean):
                            u_suffix = "" if re.search(r"[A-Za-z]", raw_val_clean) else f" {(str(raw_unit).strip() or header_unit_hint or '').strip()}"
                            pre_note = f"{raw_val_clean}{u_suffix}".strip()
                        else:
                            u_txt = (str(raw_unit).strip() or header_unit_hint or "").strip()
                            pre_note = f"{orig_num:g} {u_txt}".strip()
                except ValueError:
                    pass

        payload_out = dict(row_dict)
        if row_cat == "Commute" and std_val is not None and unit_err is None:
            base_km = std_val
            mult = 2.0 if is_one_way else 1.0
            days_num = _parse_positive_number(raw_days)
            if days_num is not None:
                mult *= days_num
            if mult != 1.0:
                std_val = round(base_km * mult, 4)
                parts_note = [f"{pre_note} ({base_km:g} km)" if pre_note else f"{base_km:g} km"]
                col_parts = [val_col_name]
                if is_one_way:
                    parts_note.append("× 2 round-trip")
                    col_parts[0] = f"{val_col_name} (×2)"
                if days_num is not None:
                    parts_note.append(f"× {days_num:g} days")
                    if mapping["days_per_week"]:
                        col_parts.append(mapping["days_per_week"])
                math_col_used = " × ".join(col_parts)
                pre_note = " ".join(parts_note)
                payload_out["_commute_normalization"] = f"{pre_note} = {std_val} km"

        norm_key, key_err = normalize_activity_key(
            row_cat, raw_type, raw_sub, std_val, std_unit,
            mapping.get("activity_type") or mapping.get("activity_value") or "",
            row_dict,
        )

        has_companion_nights = (
            row_cat == "Travel"
            and mapping["hotel_nights"] is not None
            and _parse_positive_number(raw_nights) is not None
        )

        combined_desc = f"{raw_type} {raw_sub}".strip()
        stage_idx = len(staged_rows)
        needs_row_gemini = (
            is_gemini_allowed(allow_gemini)
            and norm_key is None
            and std_val is not None
            and unit_err is None
            and row_cat in ("Waste", "Travel", "Commute")
            and bool(re.search(r"[A-Za-z]{2,}", combined_desc))
        )
        if needs_row_gemini:
            unmapped_for_gemini.append({
                "idx": stage_idx,
                "category": row_cat,
                "activity_text": combined_desc,
                "unit": std_unit,
            })

        staged_rows.append({
            "kind": "standard",
            "row_cat": row_cat,
            "scope_num": scope_num,
            "norm_key": norm_key,
            "fallback_label": (raw_type.strip() or raw_sub.strip()),
            "std_val": std_val,
            "std_unit": std_unit,
            "orig_unit": orig_unit,
            "unit_err": unit_err,
            "key_err": key_err,
            "iso_date": iso_date,
            "dept": raw_dept,
            "emp": raw_emp,
            "payload": payload_out,
            "raw_row_dict": row_dict,
            "math_col": math_col_used,
            "pre_note": pre_note,
            "sent_to_gemini": base_gemini_used or needs_row_gemini,
            "emit_primary": (mapping["activity_value"] is not None or not has_companion_nights),
            "companion_nights": _parse_positive_number(raw_nights) if has_companion_nights else None,
            "hotel_nights_col": mapping["hotel_nights"],
        })

    # Batched Row-Level Gemini Fallback for ambiguous activity descriptions
    if unmapped_for_gemini and is_gemini_allowed(allow_gemini):
        resolved_map = resolve_unmapped_rows_with_gemini(
            unmapped_for_gemini, raw_valid_keys, allow_gemini=allow_gemini
        )
        for s_idx, matched_key in resolved_map.items():
            if matched_key and 0 <= s_idx < len(staged_rows):
                f_info = factor_master.get(matched_key)
                s_item = staged_rows[s_idx]
                if f_info and _units_compatible(s_item["std_unit"], f_info["unit"]):
                    s_item["norm_key"] = matched_key
                    s_item["key_err"] = None

    prepared_items = []
    for item in staged_rows:
        if item["kind"] in {"pure_hotel", "subtotal"}:
            prepared_items.append(
                _prepare_activity_record(
                    factor_master, batch_id, item["scope_num"], confidence_score,
                    item["norm_key"], item["fallback_label"], item["std_val"], item["std_unit"],
                    item["unit_err"], item.get("key_err"), item["iso_date"], item["dept"], item["emp"],
                    item["payload"], item["math_col"], item["pre_note"], item["sent_to_gemini"],
                    item.get("orig_unit"), filename, ingested_by_user,
                )
            )
            continue

        if item["emit_primary"]:
            prepared_items.append(
                _prepare_activity_record(
                    factor_master, batch_id, item["scope_num"], confidence_score,
                    item["norm_key"], item["fallback_label"], item["std_val"], item["std_unit"],
                    item["unit_err"], item["key_err"], item["iso_date"], item["dept"], item["emp"],
                    item["payload"], item["math_col"], item["pre_note"], item["sent_to_gemini"],
                    item.get("orig_unit"), filename, ingested_by_user,
                )
            )

        if item["companion_nights"] is not None:
            nights_num = item["companion_nights"]
            hotel_payload = dict(item["raw_row_dict"])
            hotel_payload["_companion_lodging"] = f"{nights_num:g} room-nights extracted from trip row"
            hotel_key = _resolve_hotel_key(item["raw_row_dict"])
            prepared_items.append(
                _prepare_activity_record(
                    factor_master, batch_id, 6, confidence_score,
                    hotel_key, f"{hotel_key} (companion stay)", round(nights_num, 4), "room-night",
                    None, None, item["iso_date"], item["dept"], item["emp"], hotel_payload,
                    item["hotel_nights_col"] or "Hotel Nights", None, item["sent_to_gemini"],
                    "room-night", filename, ingested_by_user,
                )
            )

    calc_rows, rev_rows, co2_sum, gemini_records_count, output_records = _flush_prepared_records(
        cur, prepared_items
    )

    return {
        "column_mapping": mapping,
        "mapped_by": col_map_info["mapped_by"],
        "header_unit_hint": header_unit_hint,
        "math_basis": math_basis,
        "calculated_rows": calc_rows,
        "review_rows": rev_rows,
        "gemini_records_count": gemini_records_count,
        "total_co2e_kg": co2_sum,
        "records": output_records,
    }


def _stage_unknown_dataframe_to_review(
    cur,
    factor_master: dict,
    batch_id: int,
    df: pd.DataFrame,
    confidence_score: float,
    extracted_by_gemini: bool = False,
    filename: str = None,
    ingested_by_user: str = None,
) -> dict:
    """Stage every non-empty row from an 'Unknown'-classified sheet into standardized_activities &
    calculated_outcomes with status='needs_review' so zero uploaded rows are ever silently dropped.
    """
    col_map_info = map_columns(df, "Unknown", allow_gemini=False)
    mapping = col_map_info["mapping"]
    header_unit_hint = col_map_info["header_unit_hint"]
    math_basis = _describe_math_basis(mapping, header_unit_hint, False, "Unknown", col_map_info["mapped_by"])

    unknown_reason = "File classified as 'Unknown' — manual Scope 3 category & emission factor review required"
    prepared_items = []

    for _, row in df.iterrows():
        row_dict = {str(k): ("" if pd.isna(v) else str(v)) for k, v in row.to_dict().items()}
        if not any(v.strip() for v in row_dict.values()):
            continue

        raw_type = row_dict.get(mapping["activity_type"], "") if mapping["activity_type"] else ""
        raw_val = row_dict.get(mapping["activity_value"], "") if mapping["activity_value"] else ""
        raw_unit = row_dict.get(mapping["unit"], "") if mapping["unit"] else ""
        raw_date = row_dict.get(mapping["date_occurred"], "") if mapping["date_occurred"] else ""
        raw_dept = (row_dict.get(mapping["department"], "") if mapping["department"] else "").strip() or None
        raw_emp = (row_dict.get(mapping["employee_or_entity"], "") if mapping["employee_or_entity"] else "").strip() or None

        if not raw_type.strip():
            first_non_empty = next((v.strip() for v in row_dict.values() if v.strip()), "unknown_record")
            raw_type = first_non_empty[:120]

        std_val, std_unit, orig_unit, _ = convert_unit_with_meta(raw_val, raw_unit, header_unit_hint, "")
        iso_date = clean_date(raw_date)
        math_col = mapping["activity_value"] or "Unmapped Quantity Column"

        prepared_items.append(
            _prepare_activity_record(
                factor_master=factor_master,
                batch_id=batch_id,
                scope_num=None,
                confidence_score=confidence_score,
                norm_key=None,
                fallback_label=raw_type.strip(),
                std_val=std_val,
                std_unit=std_unit,
                unit_err=None,
                key_err=unknown_reason,
                iso_date=iso_date,
                dept=raw_dept,
                emp=raw_emp,
                payload_dict=row_dict,
                math_column=math_col,
                pre_formula_note=None,
                sent_to_gemini=bool(extracted_by_gemini),
                original_unit=orig_unit,
                filename=filename,
                ingested_by_user=ingested_by_user,
            )
        )

    _, rev_rows, _, gemini_records_count, output_records = _flush_prepared_records(cur, prepared_items)

    return {
        "column_mapping": mapping,
        "mapped_by": col_map_info["mapped_by"],
        "header_unit_hint": header_unit_hint,
        "math_basis": math_basis,
        "calculated_rows": 0,
        "review_rows": rev_rows,
        "gemini_records_count": gemini_records_count,
        "total_co2e_kg": 0.0,
        "records": output_records,
    }


def _calculate_tables_in_cursor(
    cur,
    factor_master: dict,
    batch_id: int,
    tables: list[dict],
    b_filename: str | None,
    b_user: str | None,
    allow_gemini: bool = True,
) -> dict:
    """Process all extracted tables inside an active DB cursor (supports both Scope 3 and Unknown review staging)."""
    total_calc = 0
    total_rev = 0
    total_gemini_records = 0
    total_co2 = 0.0
    first_mapping = {}
    first_math_basis = {}
    mapped_by = "fuzzy_match"
    table_summaries = []
    all_records = []

    for t in tables:
        calc_df = t.get("calc_df") if t.get("calc_df") is not None else t["df"]
        if calc_df.empty:
            continue
        t_clf = t.get("classification") or {"categories": "Unknown", "confidence": 0.0}
        if t_clf["categories"] == "Unknown":
            res = _stage_unknown_dataframe_to_review(
                cur=cur,
                factor_master=factor_master,
                batch_id=batch_id,
                df=calc_df,
                confidence_score=t_clf.get("confidence", 0.0),
                extracted_by_gemini=bool(t.get("extracted_by_gemini", False)),
                filename=b_filename,
                ingested_by_user=b_user,
            )
        else:
            res = _process_single_dataframe(
                cur=cur,
                factor_master=factor_master,
                batch_id=batch_id,
                df=calc_df,
                detected_category=t_clf["categories"],
                confidence_score=t_clf["confidence"],
                extracted_by_gemini=bool(t.get("extracted_by_gemini", False)),
                gemini_clf_sample_rows=int(t.get("gemini_clf_sample_rows", 0)),
                filename=b_filename,
                ingested_by_user=b_user,
                allow_gemini=allow_gemini,
            )

        if not first_mapping:
            first_mapping = res["column_mapping"]
            first_math_basis = res["math_basis"]
            mapped_by = res["mapped_by"]
        total_calc += res["calculated_rows"]
        total_rev += res["review_rows"]
        total_gemini_records += res["gemini_records_count"]
        total_co2 += res["total_co2e_kg"]
        all_records.extend(res["records"])
        table_summaries.append({
            "table_index": t["index"],
            "category": t_clf["categories"],
            "calculated_rows": res["calculated_rows"],
            "review_rows": res["review_rows"],
            "gemini_records_count": res["gemini_records_count"],
            "total_co2e_kg": round(res["total_co2e_kg"], 4),
            "column_mapping": res["column_mapping"],
            "math_basis": res["math_basis"],
        })

    return {
        "column_mapping": first_mapping,
        "math_basis": first_math_basis,
        "mapped_by": mapped_by,
        "tables_processed": len(table_summaries),
        "table_summaries": table_summaries,
        "calculated_rows": total_calc,
        "review_rows": total_rev,
        "gemini_records_count": total_gemini_records,
        "total_co2e_kg": round(total_co2, 4),
        "total_co2e_tonnes": round(total_co2 / 1000.0, 6),
        "records": all_records,
    }


def ingest_upload_atomic(
    filename: str,
    primary_df: pd.DataFrame,
    file_bytes: bytes,
    ingested_by: str,
    classification: dict,
    tables: list[dict],
    total_records_override: int,
    all_columns: list[str],
    allow_duplicate: bool = False,
    allow_gemini: bool = True,
) -> tuple[int, dict]:
    """All-or-nothing atomic upload transaction:
    1. Checks SHA-256 duplicate hash before writing,
    2. Inserts upload_batches + all standardized_activities + calculated_emissions + calculated_outcomes
       inside a SINGLE transaction, rolling back everything if any step fails.
    """
    file_hash = hashlib.sha256(file_bytes).hexdigest()
    conn = get_connection()
    try:
        factor_master = _load_factor_master(conn)
        with conn.cursor() as cur:
            if not allow_duplicate:
                dup = find_duplicate_batch_by_hash(file_hash, user_email=ingested_by, cur=cur)
                if dup is not None:
                    increment_metric("duplicate_uploads_blocked_total")
                    raise DuplicateUploadError(dup)

            batch_id = insert_upload_batch_in_tx(
                cur=cur,
                filename=filename,
                df=primary_df,
                file_bytes=file_bytes,
                ingested_by=ingested_by,
                detected_category=classification["categories"],
                confidence_score=classification["confidence"],
                decided_by=classification["decided_by"],
                total_records_override=total_records_override,
                all_columns=all_columns,
                file_hash_override=file_hash,
            )

            calc_summary = _calculate_tables_in_cursor(
                cur=cur,
                factor_master=factor_master,
                batch_id=batch_id,
                tables=tables,
                b_filename=filename,
                b_user=(ingested_by or "").strip().lower() or None,
                allow_gemini=allow_gemini,
            )
        conn.commit()
        increment_metric("uploads_ingested_total")
        return batch_id, calc_summary
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ingest_and_calculate_tables(batch_id: int, tables: list[dict], allow_gemini: bool = True) -> dict:
    """Process and calculate CO2e across EVERY non-empty sheet/table for an existing batch_id."""
    conn = get_connection()
    try:
        factor_master = _load_factor_master(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT filename, ingested_by_user FROM upload_batches WHERE batch_id = %s;", (batch_id,))
            b_meta = cur.fetchone()
            b_filename = b_meta[0] if b_meta else None
            b_user = b_meta[1] if b_meta else None
            summary = _calculate_tables_in_cursor(
                cur=cur,
                factor_master=factor_master,
                batch_id=batch_id,
                tables=tables,
                b_filename=b_filename,
                b_user=b_user,
                allow_gemini=allow_gemini,
            )
        conn.commit()
        return summary
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ingest_and_calculate_batch(
    batch_id: int,
    df: pd.DataFrame,
    detected_category: str,
    confidence_score: float,
) -> dict:
    """Single-table convenience wrapper around ingest_and_calculate_tables."""
    return ingest_and_calculate_tables(
        batch_id,
        [{
            "index": 1,
            "df": df,
            "calc_df": df,
            "classification": {"categories": detected_category, "confidence": confidence_score},
        }],
    )


def resolve_review_activity(
    activity_id: int,
    factor_id: int,
    standard_value: float,
    user_email: str = None,
    is_admin: bool = True,
) -> dict:
    """Approve a row from the Review List by assigning a valid factor_id and standard_value."""
    if standard_value < 0:
        raise ValueError("Activity value must be zero or positive.")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT ub.ingested_by_user, sa.status, sa.detected_category, sa.original_unit, sa.standard_unit
                FROM standardized_activities sa
                JOIN upload_batches ub ON sa.batch_id = ub.batch_id
                WHERE sa.activity_id = %s;
                """,
                (activity_id,),
            )
            act_row = cur.fetchone()
            if not act_row:
                raise LookupError(f"Activity #{activity_id} not found.")
            owner_email, act_status, act_scope, act_orig_unit, act_std_unit = act_row
            if not is_admin and user_email and (owner_email or "").lower() != user_email.lower():
                raise PermissionError("You do not have permission to resolve another user's activity.")
            if act_status != "needs_review":
                raise ValueError(f"Activity #{activity_id} is already '{act_status}' and cannot be resolved again.")

            cur.execute(
                "SELECT scope_category, activity_type, unit, co2e_factor FROM emission_factors WHERE factor_id = %s;",
                (factor_id,),
            )
            fac = cur.fetchone()
            if not fac:
                raise ValueError(f"Factor #{factor_id} not found.")
            scope_cat, act_type, unit, co2_factor = int(fac[0]), str(fac[1]), str(fac[2]), float(fac[3])

            # Guard against cross-category resolution (e.g., assigning a Travel factor to a Waste row)
            if act_scope is not None and int(act_scope) != scope_cat:
                raise ValueError(
                    f"Category mismatch: activity is Scope 3 Cat {int(act_scope)} but factor #{factor_id} "
                    f"('{act_type}') belongs to Scope 3 Cat {scope_cat}."
                )
            # Guard against incompatible physical units (e.g., resolving a 'litres' row with a 'passenger-km' factor)
            known_unit = (act_std_unit or act_orig_unit or "").strip().lower()
            if known_unit in {"litres", "liters", "litre", "liter", "ltr", "ltrs", "m3", "cbm", "gal", "gallon", "gallons", "kl"}:
                raise ValueError(
                    f"Unit mismatch: row unit '{known_unit}' is volume and is incompatible with factor unit '{unit}'."
                )
            if act_std_unit and not _units_compatible(str(act_std_unit), unit):
                raise ValueError(
                    f"Unit mismatch: activity unit '{act_std_unit}' is incompatible with factor unit '{unit}'."
                )

            co2_kg = round(float(standard_value) * co2_factor, 4)
            co2_tonnes = round(co2_kg / 1000.0, 6)
            resolved_formula = f"{float(standard_value):g} {unit} × {co2_factor:.6f} kg/{unit} = {co2_kg:,.4f} kg CO2e (Manual Review)"

            cur.execute(
                """
                UPDATE standardized_activities
                SET detected_category = %s,
                    activity_type = %s,
                    standard_value = %s,
                    standard_unit = %s,
                    calculation_formula = %s,
                    status = 'calculated',
                    review_reason = NULL
                WHERE activity_id = %s;
                """,
                (scope_cat, act_type, standard_value, unit, resolved_formula, activity_id),
            )
            cur.execute(
                """
                INSERT INTO calculated_emissions (activity_id, factor_id, total_co2e_kg, total_co2e_tonnes)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (activity_id) DO UPDATE
                    SET factor_id = EXCLUDED.factor_id,
                        total_co2e_kg = EXCLUDED.total_co2e_kg,
                        total_co2e_tonnes = EXCLUDED.total_co2e_tonnes;
                """,
                (activity_id, factor_id, co2_kg, co2_tonnes),
            )
            fac_used_str = f"#{factor_id} · {act_type} ({co2_factor:.6f} kg/{unit})"
            cur.execute(
                """
                UPDATE calculated_outcomes
                SET scope_category = %s,
                    status = 'calculated',
                    activity_type = %s,
                    standard_value = %s,
                    standard_unit = %s,
                    factor_id = %s,
                    co2e_factor = %s,
                    factor_unit = %s,
                    factor_used = %s,
                    calculation_formula = %s,
                    total_co2e_kg = %s,
                    total_co2e_tonnes = %s,
                    uncalculated_reason = NULL
                WHERE activity_id = %s;
                """,
                (
                    scope_cat, act_type, standard_value, unit,
                    factor_id, co2_factor, unit, fac_used_str,
                    resolved_formula, co2_kg, co2_tonnes, activity_id,
                ),
            )
        conn.commit()
        return {"activity_id": activity_id, "factor_id": factor_id, "total_co2e_kg": co2_kg}
    finally:
        conn.close()
