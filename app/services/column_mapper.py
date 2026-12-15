"""Column Mapping Service: Wide Monthly Unpivoting + Fuzzy Match first, then Gemini fallback.

Maps arbitrary user spreadsheet/table headers to standardized Scope 3 schema fields:
- activity_type       : primary mode / vehicle / waste stream / airline
- subtype_or_disposal : disposal method (Waste) or fuel type (Commute)
- activity_value      : numeric distance or weight
- hotel_nights        : hotel / lodging nights column (for Travel trips & hotel_stay rows)
- days_per_week       : commuting frequency column (days/week or working days)
- unit                : explicit unit column (if present)
- date_occurred       : activity or transaction date
- department          : department, site, or office location
- employee_or_entity  : employee ID/name, passenger, attendee, or vendor
"""
import difflib
import json
import re
import time
import pandas as pd
from google import genai
from app.config import GEMINI_API_KEY

FUZZY_THRESHOLD = 0.76

MONTH_PATTERN = re.compile(
    r"^(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.IGNORECASE,
)
SUMMARY_COL_PATTERN = re.compile(r"^(grand\s+)?total\b|^ytd\b|^annual\b", re.IGNORECASE)

FIELD_ALIASES = {
    "activity_type": [
        "mode", "mode of travel", "travel mode", "transport mode", "conveyance mode",
        "vehicle type", "vehicle", "vehicle category", "commute mode", "transit choice",
        "waste type", "type of garbage", "garbage type", "waste stream", "material stream",
        "stream type", "activity type", "activity details", "entry type",
        "airline", "carrier", "flight no", "flight number", "outbound flight",
    ],
    "subtype_or_disposal": [
        "disposal", "disposal method", "disposal route", "treatment route",
        "dumping processing yard", "processing yard", "treatment method",
        "own vehicle fuel", "fuel type", "fuel", "cabin class", "class",
    ],
    "hotel_nights": [
        "hotel nights", "no of nights", "room nights", "nights stayed", "nights",
    ],
    "days_per_week": [
        "days per week", "wfo days per wk", "onsite days wk", "days commuted",
        "days in office", "working days", "office days",
    ],
    "activity_value": [
        "distance", "distance km", "distance kms", "distance miles", "distance mi",
        "haul km", "passenger km", "passenger miles", "mileage", "miles",
        "one way km", "one way miles", "approx km one way", "home to campus km",
        "round trip km", "round trip miles", "commute distance", "qty", "quantity",
        "quantity kg", "amount", "weight", "weight kg", "approx wt kg", "mass kg",
        "net weight", "waste weight", "tonnes",
    ],
    "unit": [
        "unit", "units", "uom", "unit of measure", "measurement unit",
    ],
    "date_occurred": [
        "date", "travel date", "booking date", "trip date", "collection day",
        "pickup date", "activity date", "transaction date", "month", "period",
    ],
    "department": [
        "dept", "department", "reporting office", "office location", "location",
        "plant site", "facility", "branch", "site", "venue city",
    ],
    "employee_or_entity": [
        "emp id", "employee id", "emp code", "employee", "employee name",
        "passenger", "passenger name", "attendee", "staff code", "badge no", "emp dept",
        "vendor", "collected by", "hauler", "supplier",
    ],
}

NON_ACTIVITY_NUMERIC = {
    "cost", "cost inr", "fare", "fare inr", "price", "price usd", "per diem",
    "per diem inr", "rate", "ticket cost", "reimbursement", "no of bags", "bags",
    "residence pincode", "pincode", "zip", "emp code", "employee id",
    "wfh days", "remote days wk",
}

_gemini_client = None


def _norm_header(col: str) -> str:
    text = re.sub(r"[_\-/().,:;]+", " ", str(col).lower())
    return re.sub(r"\s+", " ", text).strip()


def extract_unit_hint_from_header(col_name: str) -> str:
    """Detect unit embedded inside a header like 'Distance (km)', 'Approx Wt (Kg)', or 'Apr-26 (kg)'."""
    if not col_name:
        return ""
    norm = _norm_header(col_name)
    tokens = set(norm.split())
    if tokens & {"km", "kms", "pkm", "vkm", "kilometer", "kilometers", "kilometre", "kilometres"} or "one way km" in norm:
        return "km"
    if tokens & {"mile", "miles", "mi", "mileage", "pmi"} or "one way miles" in norm:
        return "miles"
    if tokens & {"kg", "kgs", "kilogram", "kilograms"}:
        return "kg"
    if tokens & {"g", "gm", "gms", "gram", "grams"}:
        return "g"
    if tokens & {"ton", "tons", "tonne", "tonnes", "mt"} or "metric ton" in norm:
        return "tonnes"
    if tokens & {"night", "nights"} or "room night" in norm:
        return "room-night"
    return ""


def unpivot_wide_monthly_table(df: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """Detect wide monthly summary tables (e.g. 'Apr-26 (kg)', 'May-26 (kg)', ..., 'Total (kg)')
    and unpivot them into clean long-format activity rows without double-counting totals.
    """
    cols = [str(c) for c in df.columns.tolist()]
    month_cols = [c for c in cols if MONTH_PATTERN.search(c.strip())]
    if len(month_cols) < 3:
        return df, False

    summary_cols = [c for c in cols if c not in month_cols and SUMMARY_COL_PATTERN.search(_norm_header(c))]
    id_cols = [c for c in cols if c not in month_cols and c not in summary_cols]
    if not id_cols:
        return df, False

    unit_hint = ""
    for mc in month_cols:
        unit_hint = extract_unit_hint_from_header(mc)
        if unit_hint:
            break

    qty_col = f"Quantity ({unit_hint})" if unit_hint else "Quantity"
    work = df[id_cols + month_cols].copy()

    # Drop summary "Total" rows at the bottom of the table
    first_id = id_cols[0]
    work = work[~work[first_id].astype(str).str.strip().str.lower().isin({"total", "grand total", "sum"})]

    melted = work.melt(id_vars=id_cols, value_vars=month_cols, var_name="Period", value_name=qty_col)
    melted["Period"] = melted["Period"].astype(str).apply(lambda s: re.sub(r"\s*\([^)]*\)", "", s).strip())
    melted = melted[melted[qty_col].astype(str).str.strip().ne("")].reset_index(drop=True)
    return melted, True


def _best_fuzzy_score(norm_col: str, aliases: list[str]) -> float:
    best = 0.0
    for alias in aliases:
        if norm_col == alias:
            return 1.0
        if len(alias) >= 4 and (f" {alias} " in f" {norm_col} "):
            best = max(best, 0.90)
        ratio = difflib.SequenceMatcher(None, norm_col, alias).ratio()
        best = max(best, ratio)
    return best


def _fuzzy_map_columns(columns: list[str]) -> tuple[dict, dict]:
    """Deterministically match user columns to target schema fields using alias + fuzzy similarity."""
    mapping = {field: None for field in FIELD_ALIASES}
    scores = {field: 0.0 for field in FIELD_ALIASES}
    used_cols = set()

    field_order = [
        "unit",
        "hotel_nights",
        "days_per_week",
        "subtype_or_disposal",
        "activity_value",
        "activity_type",
        "date_occurred",
        "employee_or_entity",
        "department",
    ]

    for field in field_order:
        best_col, best_score = None, 0.0
        for col in columns:
            if col in used_cols:
                continue
            norm_col = _norm_header(col)
            if not norm_col:
                continue
            if field == "activity_value" and norm_col in NON_ACTIVITY_NUMERIC:
                continue
            score = _best_fuzzy_score(norm_col, FIELD_ALIASES[field])
            if score > best_score:
                best_score = score
                best_col = col

        if best_col is not None and best_score >= FUZZY_THRESHOLD:
            mapping[field] = best_col
            scores[field] = round(best_score, 3)
            used_cols.add(best_col)

    return mapping, scores


def _gemini_map_missing(df: pd.DataFrame, current_mapping: dict, category: str) -> dict:
    """Ask Gemini 2.5 Flash ONLY to fill unmapped fields when fuzzy matching couldn't resolve critical columns."""
    global _gemini_client
    if not GEMINI_API_KEY:
        return current_mapping
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)

    used = {v for v in current_mapping.values() if v}
    available_cols = [c for c in df.columns.tolist() if c not in used]
    missing_fields = [k for k, v in current_mapping.items() if v is None]
    if not available_cols or not missing_fields:
        return current_mapping

    sample_txt = df.head(3).to_string(index=False)
    prompt = f"""
You are mapping spreadsheet columns for a Scope 3 ({category}) carbon emissions dataset.

Available unmapped columns from the file:
{available_cols}

Sample rows:
{sample_txt}

Map any relevant columns from the available list to these missing target fields (use null if no column fits):
{missing_fields}

Field meanings:
- activity_type: travel mode (flight/train/car/hotel), commute vehicle (bus/metro/car/bike), or waste type (paper/food/plastic/MSW)
- subtype_or_disposal: waste disposal method (landfill/recycled/compost/incineration) or vehicle fuel (petrol/diesel)
- activity_value: numeric distance or weight (NOT money/cost/fare)
- hotel_nights: numeric hotel or room nights stayed
- days_per_week: commuting days per week or working days
- unit: measurement unit column (km, miles, kg, tonnes)
- date_occurred: date or period column
- department: department or office/site column
- employee_or_entity: employee, passenger, or vendor column

Reply ONLY with valid JSON mapping field -> exact column name or null.
"""
    for attempt in range(2):
        try:
            resp = _gemini_client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
            )
            raw = resp.text.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()
            parsed = json.loads(raw)
            updated = dict(current_mapping)
            for field in missing_fields:
                candidate = parsed.get(field)
                if candidate in available_cols and candidate not in updated.values():
                    updated[field] = candidate
            return updated
        except Exception:
            if attempt == 0:
                time.sleep(2)
    return current_mapping


def map_columns(df: pd.DataFrame, category: str = "") -> dict:
    """Map DataFrame columns via Fuzzy Match first, falling back to Gemini only if critical fields are missing."""
    cols = [str(c) for c in df.columns.tolist()]
    mapping, scores = _fuzzy_map_columns(cols)
    mapped_by = "fuzzy_match"

    has_quantity = mapping["activity_value"] is not None or mapping["hotel_nights"] is not None
    has_activity = mapping["activity_type"] is not None or mapping["subtype_or_disposal"] is not None or mapping["hotel_nights"] is not None

    if not has_quantity or not has_activity:
        updated = _gemini_map_missing(df, mapping, category)
        if updated != mapping:
            mapped_by = "fuzzy_plus_gemini"
            mapping = updated

    val_col = mapping.get("activity_value") or ""
    header_unit_hint = extract_unit_hint_from_header(val_col)
    is_one_way_distance = "one way" in _norm_header(val_col)

    return {
        "mapping": mapping,
        "fuzzy_scores": scores,
        "mapped_by": mapped_by,
        "header_unit_hint": header_unit_hint,
        "is_one_way_distance": is_one_way_distance,
    }
