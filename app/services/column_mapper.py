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
import pandas as pd
from app.logger import get_logger
from app.services.classifier_service import call_gemini_with_timeout, is_gemini_allowed
from app.services.pii_masker import mask_dataframe_for_gemini

_log = get_logger("column_mapper")

FUZZY_THRESHOLD = 0.76

MONTH_PATTERN = re.compile(
    r"^(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
    re.IGNORECASE,
)
SUMMARY_COL_PATTERN = re.compile(r"^(grand\s+)?total\b|^ytd\b|^annual\b", re.IGNORECASE)

FIELD_ALIASES = {
    "activity_type": [
        "mode", "mode of travel", "mode of journey", "mode used", "travel mode",
        "transport mode", "conveyance mode", "conveyance", "main way of getting to work",
        "how do you get to office on most days", "mode of travel to office",
        "what is your primary mode of commuting",
        "vehicle type", "vehicle", "vehicle category", "vehicle make", "car category",
        "commute mode", "commute method", "expense type", "trip type",
        "transit choice", "seat type", "route name", "shuttle no",
        "waste type", "type of garbage", "garbage type", "waste stream", "waste fraction",
        "material", "material stream", "commodity", "debris type", "description of scrap",
        "description of waste", "asset type", "load type", "product category",
        "stream type", "activity type", "activity details", "entry type", "category",
        "airline", "airline code", "carrier", "carrier cd", "flight no", "flight number",
        "outbound flight", "train name", "train no", "train number",
        "cab", "cab regn", "cab reg", "cab no", "cab number", "vehicle no", "vehicle regn",
        "trip kind", "shuttle route", "opted for company transport",
    ],
    "subtype_or_disposal": [
        "disposal", "disposal method", "disposal route", "mode of disposal", "current fate",
        "fate", "sent to", "treatment", "treatment route", "service type",
        "dumping processing yard", "dump site c d plant", "processing yard", "treatment method",
        "disposed at", "dropoff site", "channelised to", "aggregator", "party",
        "own vehicle fuel", "vehicle fuel", "fuel type", "fuel",
        "is your vehicle petrol diesel cng or electric",
        "cabin class", "booking class", "cabin cd", "class of service", "class",
    ],
    "hotel_nights": [
        "hotel nights", "no of nights", "room nights", "nights stayed", "nights",
    ],
    "days_per_week": [
        "days per week", "wfo days per wk", "onsite days wk", "days commuted",
        "days in office", "office days travelled", "office attendance days week",
        "how many days did you come to office last week", "working days", "office days",
    ],
    "activity_value": [
        "km", "kms", "distance", "distance km", "distance kms", "distance miles", "distance mi",
        "dist mi", "dist km", "route km", "business miles", "segment miles",
        "actual kms", "actual km", "planned kms", "planned km", "total kms", "total run km",
        "approx kms", "kms claimed", "stage km", "gcd km", "route length km",
        "home to work distance km", "home distance km",
        "roughly how many km is your home from office",
        "zone distance slab", "haul km", "passenger km", "passenger miles", "mileage", "miles",
        "miles flown", "one way km", "one way kms", "avg one way km", "one way miles",
        "approx km one way", "home to campus km", "round trip km", "round trip miles",
        "daily round trip miles", "commute distance", "qty", "quantity", "quantity kg",
        "qty sold kgs", "quantity tonnes", "total quantity mt", "tonnage", "tonnage mt",
        "est tonnes", "garbage lifted tons", "wet input kg", "sample wt kg", "total kg",
        "kg collected", "weight", "weight kg", "weight lbs", "weight tonnes", "weight t",
        "wt in tons", "gross wt", "approx wt kg", "mass kg", "net weight", "net wt kg",
        "waste weight", "load weight", "tonnes", "tons", "kgs",
    ],
    "unit": [
        "unit", "units", "uom", "unit of measure", "measurement unit",
    ],
    "date_occurred": [
        "date", "travel date", "booking date", "trip date", "collection day",
        "pickup date", "activity date", "transaction date", "posting date", "service date",
        "report date", "departure date", "recycling date", "check in", "check out",
        "journey dt", "journey on", "doj", "dep dt", "log date", "date of sale",
        "garage out date", "visit date", "month", "period",
    ],
    "department": [
        "dept", "department", "reporting office", "office location", "location",
        "plant site", "facility", "branch", "site", "venue city",
        "which office do you report to", "pick up zone",
    ],
    "employee_or_entity": [
        "emp id", "employee id", "emp code", "traveller emp code", "employee number",
        "emp no", "employee", "employee name", "staff", "pax name", "guest", "driver",
        "passenger name", "attendee", "staff code", "badge no", "emp dept",
        "vendor", "collected by", "hauler", "supplier", "transporter", "contractor",
    ],
}

NON_ACTIVITY_NUMERIC = {
    "amount", "amount inr", "total amount", "approved amount", "invoice amount",
    "cost", "cost inr", "fare", "fare inr", "fare paid", "basic fare", "total fare",
    "ticket fare", "tickets cost", "stay cost", "tkt amt", "price", "price usd",
    "price gbp", "unit price", "total", "total cost", "total cost usd", "freight cost",
    "total charges", "charge", "claim value", "rate mile",
    "per diem", "per diem inr", "rate", "rate per kg", "ticket cost", "reimbursement",
    "claim amt", "transaction amount", "amount paid", "bill amount", "sale value",
    "landfill tipping fee", "monthly deduction", "toll parking", "k3", "yq",
    "no of bags", "bags", "no of units", "number of units", "total units",
    "passengers", "riders", "trips", "truck loads", "trips made", "passengers boarded",
    "opening km", "closing km", "odometer", "kwh consumed", "litres", "net pay",
    "machine hours", "garden trimmings kg", "compost output kg",
    "residence pincode", "pincode", "zip", "emp code", "employee id",
    "employee number", "emp no", "wfh days", "remote days wk", "sl", "sl no", "seg id",
}

_NON_ACTIVITY_PATTERN = re.compile(
    r"\b(?:amount|price|cost|fare|charge|charges|inr|usd|gbp|eur|rupees|pay|salary|"
    r"deduction|tipping\s+fee|reimbursement|claim\s+amt|claim\s+value|passengers|riders)\b",
    re.IGNORECASE,
)


def _norm_header(col: str) -> str:
    text = re.sub(r"[_\-/()\[\].,:;]+", " ", str(col).lower())
    return re.sub(r"\s+", " ", text).strip()


def extract_unit_hint_from_header(col_name: str) -> str:
    """Detect unit embedded inside a header like 'Distance (km)', 'Weight (T)', 'Mass [kg]', or 'Waste (Ltrs)'."""
    if not col_name:
        return ""
    norm = _norm_header(col_name)
    tokens = set(norm.split())
    if tokens & {"km", "kms", "pkm", "vkm", "kilometer", "kilometers", "kilometre", "kilometres"} or "one way km" in norm:
        return "km"
    if tokens & {"mile", "miles", "mi", "mileage", "pmi"} or "one way miles" in norm:
        return "miles"
    if tokens & {"nmi", "nm"} or "nautical mile" in norm:
        return "nautical miles"
    if tokens & {"meter", "meters", "metre", "metres"}:
        return "meters"
    if tokens & {"yard", "yards", "yd", "yds"}:
        return "yards"
    if tokens & {"foot", "feet", "ft"}:
        return "feet"
    if tokens & {"kg", "kgs", "kilogram", "kilograms", "kilogramme", "kilogrammes", "kilo", "kilos"}:
        return "kg"
    if tokens & {"g", "gm", "gms", "gram", "grams", "gramme", "grammes"}:
        return "g"
    if tokens & {"mg", "milligram", "milligrams"}:
        return "mg"
    if "short ton" in norm or "us ton" in norm:
        return "short tons"
    if "long ton" in norm or "imperial ton" in norm or "uk ton" in norm:
        return "long tons"
    if tokens & {"ton", "tons", "tonne", "tonnes", "mt", "t", "tn"} or "metric ton" in norm:
        return "tonnes"
    if tokens & {"quintal", "quintals", "qtl"}:
        return "quintals"
    if tokens & {"lb", "lbs", "pound", "pounds"}:
        return "lbs"
    if tokens & {"oz", "ounce", "ounces"}:
        return "oz"
    if tokens & {"m3", "cbm"} or "cubic meter" in norm or "cubic metre" in norm:
        return "m3"
    if tokens & {"litre", "litres", "liter", "liters", "ltr", "ltrs"}:
        return "litres"
    if tokens & {"night", "nights"} or "room night" in norm:
        return "room-night"
    if tokens & {"hour", "hours", "hr", "hrs"}:
        return "hour"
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
        "activity_value",
        "subtype_or_disposal",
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
            if field in {"activity_value", "unit", "activity_type"} and (
                norm_col in NON_ACTIVITY_NUMERIC or _NON_ACTIVITY_PATTERN.search(norm_col)
            ):
                continue
            col_tokens = set(norm_col.split())
            if field == "subtype_or_disposal" and (col_tokens & {"date", "dt"}):
                continue
            if field == "date_occurred" and "type" in col_tokens:
                continue
            score = _best_fuzzy_score(norm_col, FIELD_ALIASES[field])
            if field == "activity_value" and score >= FUZZY_THRESHOLD:
                col_tokens = set(norm_col.split())
                if col_tokens & {"actual", "net", "claimed", "verified"}:
                    score += 0.02
                elif col_tokens & {"planned", "plan", "est", "estimated", "approx", "target"}:
                    score -= 0.03
            if score > best_score:
                best_score = score
                best_col = col

        if best_col is not None and best_score >= FUZZY_THRESHOLD:
            mapping[field] = best_col
            scores[field] = round(best_score, 3)
            used_cols.add(best_col)

    return mapping, scores


def _gemini_map_missing(df: pd.DataFrame, current_mapping: dict, category: str, allow_gemini: bool = True) -> dict:
    """Ask Gemini 2.5 Flash (with PII masked & hard timeout) ONLY to fill unmapped critical columns."""
    if not is_gemini_allowed(allow_gemini):
        return current_mapping

    used = {v for v in current_mapping.values() if v}
    available_cols = [c for c in df.columns.tolist() if c not in used]
    missing_fields = [k for k, v in current_mapping.items() if v is None]
    if not available_cols or not missing_fields:
        return current_mapping

    masked_df = mask_dataframe_for_gemini(df[available_cols], max_rows=3)
    sample_txt = masked_df.to_string(index=False)
    prompt = f"""
You are mapping spreadsheet columns for a Scope 3 ({category}) carbon emissions dataset.

Available unmapped columns from the file:
{available_cols}

Sample rows (PII redacted):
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
    try:
        raw = call_gemini_with_timeout(prompt)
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
    except Exception as exc:
        _log.warning("Gemini column-mapping fallback skipped (%s): %s", type(exc).__name__, exc)
        return current_mapping


def map_columns(df: pd.DataFrame, category: str = "", allow_gemini: bool = True) -> dict:
    """Map DataFrame columns via Fuzzy Match first, falling back to Gemini only if critical fields are missing."""
    cols = [str(c) for c in df.columns.tolist()]
    mapping, scores = _fuzzy_map_columns(cols)
    mapped_by = "fuzzy_match"

    has_quantity = mapping["activity_value"] is not None or mapping["hotel_nights"] is not None
    has_activity = mapping["activity_type"] is not None or mapping["subtype_or_disposal"] is not None or mapping["hotel_nights"] is not None

    if (not has_quantity or not has_activity) and is_gemini_allowed(allow_gemini):
        updated = _gemini_map_missing(df, mapping, category, allow_gemini=allow_gemini)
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
