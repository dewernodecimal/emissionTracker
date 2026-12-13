"""Column Mapping Service: Fuzzy Match first, then Gemini fallback.

Maps arbitrary user spreadsheet/table headers to standardized Scope 3 schema fields:
- activity_type       : primary mode / vehicle / waste stream / airline
- subtype_or_disposal : disposal method (Waste) or fuel type (Commute)
- activity_value      : numeric distance, weight, or hotel nights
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

# Curated normalized aliases per target field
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
    "activity_value": [
        "distance", "distance km", "distance miles", "haul km", "passenger km",
        "one way km", "approx km one way", "home to campus km", "round trip km",
        "commute distance", "qty", "quantity", "amount", "weight", "weight kg",
        "approx wt kg", "mass kg", "net weight", "waste weight", "tonnes",
        "hotel nights", "no of nights", "room nights", "nights stayed", "nights",
    ],
    "unit": [
        "unit", "units", "uom", "unit of measure", "measurement unit",
    ],
    "date_occurred": [
        "date", "travel date", "booking date", "trip date", "collection day",
        "pickup date", "activity date", "transaction date", "month",
    ],
    "department": [
        "dept", "department", "reporting office", "office location", "location",
        "plant site", "facility", "branch", "site", "venue city",
    ],
    "employee_or_entity": [
        "emp id", "employee id", "emp code", "employee", "employee name",
        "passenger name", "attendee", "staff code", "badge no", "emp dept",
        "vendor", "collected by", "hauler", "supplier",
    ],
}

# Columns that contain numbers (money/IDs/counts) which must NOT be mistaken for activity_value
NON_ACTIVITY_NUMERIC = {
    "cost", "cost inr", "fare", "fare inr", "price", "price usd", "per diem",
    "per diem inr", "rate", "ticket cost", "reimbursement", "no of bags", "bags",
    "residence pincode", "pincode", "zip", "emp code", "employee id",
    "days per week", "wfo days per wk", "wfh days", "onsite days wk", "remote days wk",
}

_gemini_client = None


def _norm_header(col: str) -> str:
    text = re.sub(r"[_\-/().,:;]+", " ", str(col).lower())
    return re.sub(r"\s+", " ", text).strip()


def extract_unit_hint_from_header(col_name: str, category: str = "") -> str:
    """Detect unit embedded inside a header like 'Distance (km)', 'Approx Wt (Kg)', or 'Hotel Nights'."""
    if not col_name:
        return ""
    norm = _norm_header(col_name)
    tokens = set(norm.split())
    if tokens & {"km", "kms", "kilometer", "kilometers"} or "one way km" in norm:
        return "km"
    if tokens & {"mile", "miles", "mi"}:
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


def _best_fuzzy_score(norm_col: str, aliases: list[str]) -> float:
    best = 0.0
    for alias in aliases:
        if norm_col == alias:
            return 1.0
        # High score if alias is a full multi-character token inside norm_col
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

    # Priority order ensures core calculation fields claim their best columns first
    field_order = [
        "unit",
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
- activity_value: numeric distance, weight, or hotel nights (NOT money/cost/fare)
- unit: measurement unit column (km, miles, kg, tonnes)
- date_occurred: date column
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

    # Critical fields needed for emissions calculation: activity_value and (activity_type or subtype_or_disposal)
    missing_critical = (
        mapping["activity_value"] is None
        or (mapping["activity_type"] is None and mapping["subtype_or_disposal"] is None)
    )

    if missing_critical:
        updated = _gemini_map_missing(df, mapping, category)
        if updated != mapping:
            mapped_by = "fuzzy_plus_gemini"
            mapping = updated

    header_unit_hint = extract_unit_hint_from_header(mapping.get("activity_value") or "", category)

    return {
        "mapping": mapping,
        "fuzzy_scores": scores,
        "mapped_by": mapped_by,
        "header_unit_hint": header_unit_hint,
    }
