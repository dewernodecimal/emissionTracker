"""Deterministic Unit Master and Value Cleaner (No AI used for math or unit conversion).

Converts messy values and units (miles, grams, metric tons, pounds, room-nights)
into standard base units matching PostgreSQL emission_factors:
- Distance -> 'km'
- Weight   -> 'kg'
- Lodging  -> 'room-night'
"""
import re
import pandas as pd

# Fixed Unit Master lookup: alias -> (standard_unit, multiplier_to_standard)
UNIT_MASTER = {
    # Distance -> km
    "km": ("km", 1.0),
    "kms": ("km", 1.0),
    "kilometer": ("km", 1.0),
    "kilometers": ("km", 1.0),
    "kilometre": ("km", 1.0),
    "kilometres": ("km", 1.0),
    "passenger-km": ("km", 1.0),
    "passenger km": ("km", 1.0),
    "pkm": ("km", 1.0),
    "vehicle-km": ("km", 1.0),
    "vehicle km": ("km", 1.0),
    "vkm": ("km", 1.0),
    "km/day": ("km", 1.0),
    "kms/day": ("km", 1.0),
    "mile": ("km", 1.609344),
    "miles": ("km", 1.609344),
    "mi": ("km", 1.609344),
    "passenger-mile": ("km", 1.609344),
    "passenger-miles": ("km", 1.609344),
    "passenger mile": ("km", 1.609344),
    "passenger miles": ("km", 1.609344),
    "pmi": ("km", 1.609344),
    "vehicle-mile": ("km", 1.609344),
    "vehicle-miles": ("km", 1.609344),
    "vehicle mile": ("km", 1.609344),
    "vehicle miles": ("km", 1.609344),
    "mile/day": ("km", 1.609344),
    "miles/day": ("km", 1.609344),
    "mi/day": ("km", 1.609344),
    "nautical mile": ("km", 1.852),
    "nautical miles": ("km", 1.852),
    "nmi": ("km", 1.852),
    "nm": ("km", 1.852),
    "m": ("km", 0.001),
    "meter": ("km", 0.001),
    "meters": ("km", 0.001),
    "metre": ("km", 0.001),
    "metres": ("km", 0.001),

    # Mass / Weight -> kg
    "kg": ("kg", 1.0),
    "kgs": ("kg", 1.0),
    "kilogram": ("kg", 1.0),
    "kilograms": ("kg", 1.0),
    "g": ("kg", 0.001),
    "gm": ("kg", 0.001),
    "gms": ("kg", 0.001),
    "gram": ("kg", 0.001),
    "grams": ("kg", 0.001),
    "ton": ("kg", 1000.0),
    "tons": ("kg", 1000.0),
    "tonne": ("kg", 1000.0),
    "tonnes": ("kg", 1000.0),
    "metric ton": ("kg", 1000.0),
    "metric tons": ("kg", 1000.0),
    "mt": ("kg", 1000.0),
    "t": ("kg", 1000.0),
    "lb": ("kg", 0.453592),
    "lbs": ("kg", 0.453592),
    "pound": ("kg", 0.453592),
    "pounds": ("kg", 0.453592),

    # Hotel Lodging -> room-night
    "night": ("room-night", 1.0),
    "nights": ("room-night", 1.0),
    "room-night": ("room-night", 1.0),
    "room-nights": ("room-night", 1.0),
    "room night": ("room-night", 1.0),
    "room nights": ("room-night", 1.0),

    # Homeworking -> hour
    "hour": ("hour", 1.0),
    "hours": ("hour", 1.0),
    "hr": ("hour", 1.0),
    "hrs": ("hour", 1.0),
    "working hour": ("hour", 1.0),
    "working hours": ("hour", 1.0),
    "fte working hour": ("hour", 1.0),
    "per fte working hour": ("hour", 1.0),
}


def _normalize_unit_key(unit_str: str) -> str:
    if not unit_str:
        return ""
    cleaned = re.sub(r"[._]+", " ", str(unit_str).strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def clean_and_convert_unit(
    raw_value,
    raw_unit: str = "",
    header_unit_hint: str = "",
    category: str = "",
) -> tuple[float | None, str | None, str | None]:
    """Parse numeric value + unit and convert via UNIT_MASTER.
    Returns (standard_value, standard_unit, error_reason).
    """
    if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)):
        return None, None, "Missing numeric activity value"

    val_str = str(raw_value).strip()
    if not val_str or val_str.lower() in {"nan", "none", "null", "-", "na", "n/a"}:
        return None, None, "Missing numeric activity value"

    # Extract first signed floating number and optional trailing unit text (e.g. "1,150 km", "-12 km")
    match = re.search(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*([A-Za-z/\- ]*)", val_str)
    if not match:
        return None, None, f"Could not parse numeric value from '{val_str}'"

    try:
        numeric_val = float(match.group(1).replace(",", ""))
    except ValueError:
        return None, None, f"Invalid number '{val_str}'"

    if numeric_val < 0:
        return None, None, f"Negative activity value ({numeric_val}) requires review"

    inline_unit = _normalize_unit_key(match.group(2))
    explicit_unit = _normalize_unit_key(raw_unit)
    hint_unit = _normalize_unit_key(header_unit_hint)

    chosen_unit = ""
    for candidate in (explicit_unit, inline_unit, hint_unit):
        if candidate and candidate not in {"nan", "none"}:
            chosen_unit = candidate
            break

    if not chosen_unit:
        chosen_unit = "kg" if category == "Waste" else "km"

    if chosen_unit not in UNIT_MASTER:
        return None, None, f"Unrecognized unit '{chosen_unit}' not in Unit Master"

    std_unit, multiplier = UNIT_MASTER[chosen_unit]
    std_val = round(numeric_val * multiplier, 4)
    return std_val, std_unit, None


def clean_date(raw_date) -> str | None:
    """Safely parse varied date formats into YYYY-MM-DD for PostgreSQL DATE column."""
    if raw_date is None:
        return None
    txt = str(raw_date).strip()
    if not txt or txt.lower() in {"nan", "none", "nat", ""}:
        return None
    order = (False, True) if re.match(r"^\d{4}[-/]", txt) else (True, False)
    for dayfirst in order:
        try:
            dt = pd.to_datetime(txt, dayfirst=dayfirst, errors="raise")
            if pd.notna(dt):
                return dt.strftime("%Y-%m-%d")
        except Exception:
            continue
    return None
