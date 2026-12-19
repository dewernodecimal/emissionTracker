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
    "pass-km": ("km", 1.0),
    "pass km": ("km", 1.0),
    "pkm": ("km", 1.0),
    "vehicle-km": ("km", 1.0),
    "vehicle km": ("km", 1.0),
    "vkm": ("km", 1.0),
    "km/day": ("km", 1.0),
    "kms/day": ("km", 1.0),
    "km/trip": ("km", 1.0),
    "kms/trip": ("km", 1.0),
    "mile": ("km", 1.609344),
    "miles": ("km", 1.609344),
    "mi": ("km", 1.609344),
    "passenger-mile": ("km", 1.609344),
    "passenger-miles": ("km", 1.609344),
    "passenger mile": ("km", 1.609344),
    "passenger miles": ("km", 1.609344),
    "pass-mile": ("km", 1.609344),
    "pass-miles": ("km", 1.609344),
    "pmi": ("km", 1.609344),
    "vehicle-mile": ("km", 1.609344),
    "vehicle-miles": ("km", 1.609344),
    "vehicle mile": ("km", 1.609344),
    "vehicle miles": ("km", 1.609344),
    "mile/day": ("km", 1.609344),
    "miles/day": ("km", 1.609344),
    "mi/day": ("km", 1.609344),
    "mile/trip": ("km", 1.609344),
    "miles/trip": ("km", 1.609344),
    "nautical mile": ("km", 1.852),
    "nautical miles": ("km", 1.852),
    "nmi": ("km", 1.852),
    "nm": ("km", 1.852),
    "m": ("km", 0.001),
    "meter": ("km", 0.001),
    "meters": ("km", 0.001),
    "metre": ("km", 0.001),
    "metres": ("km", 0.001),
    "yard": ("km", 0.0009144),
    "yards": ("km", 0.0009144),
    "yd": ("km", 0.0009144),
    "yds": ("km", 0.0009144),
    "foot": ("km", 0.0003048),
    "feet": ("km", 0.0003048),
    "ft": ("km", 0.0003048),
    "cm": ("km", 0.00001),
    "centimeter": ("km", 0.00001),
    "centimeters": ("km", 0.00001),
    "centimetre": ("km", 0.00001),
    "centimetres": ("km", 0.00001),

    # Mass / Weight -> kg
    "kg": ("kg", 1.0),
    "kgs": ("kg", 1.0),
    "kilogram": ("kg", 1.0),
    "kilograms": ("kg", 1.0),
    "kilogramme": ("kg", 1.0),
    "kilogrammes": ("kg", 1.0),
    "kilo": ("kg", 1.0),
    "kilos": ("kg", 1.0),
    "kg/day": ("kg", 1.0),
    "kgs/day": ("kg", 1.0),
    "kg/week": ("kg", 1.0),
    "kg/month": ("kg", 1.0),
    "g": ("kg", 0.001),
    "gm": ("kg", 0.001),
    "gms": ("kg", 0.001),
    "gram": ("kg", 0.001),
    "grams": ("kg", 0.001),
    "gramme": ("kg", 0.001),
    "grammes": ("kg", 0.001),
    "mg": ("kg", 0.000001),
    "milligram": ("kg", 0.000001),
    "milligrams": ("kg", 0.000001),
    "ton": ("kg", 1000.0),
    "tons": ("kg", 1000.0),
    "tonne": ("kg", 1000.0),
    "tonnes": ("kg", 1000.0),
    "metric ton": ("kg", 1000.0),
    "metric tons": ("kg", 1000.0),
    "metric tonne": ("kg", 1000.0),
    "metric tonnes": ("kg", 1000.0),
    "mt": ("kg", 1000.0),
    "m t": ("kg", 1000.0),
    "t": ("kg", 1000.0),
    "te": ("kg", 1000.0),
    "tonnes/month": ("kg", 1000.0),
    "mt/month": ("kg", 1000.0),
    "short ton": ("kg", 907.18474),
    "short tons": ("kg", 907.18474),
    "us ton": ("kg", 907.18474),
    "us tons": ("kg", 907.18474),
    "long ton": ("kg", 1016.04691),
    "long tons": ("kg", 1016.04691),
    "imperial ton": ("kg", 1016.04691),
    "imperial tons": ("kg", 1016.04691),
    "uk ton": ("kg", 1016.04691),
    "uk tons": ("kg", 1016.04691),
    "quintal": ("kg", 100.0),
    "quintals": ("kg", 100.0),
    "qtl": ("kg", 100.0),
    "lb": ("kg", 0.45359237),
    "lbs": ("kg", 0.45359237),
    "pound": ("kg", 0.45359237),
    "pounds": ("kg", 0.45359237),
    "oz": ("kg", 0.0283495231),
    "ounce": ("kg", 0.0283495231),
    "ounces": ("kg", 0.0283495231),

    # Hotel Lodging -> room-night
    "night": ("room-night", 1.0),
    "nights": ("room-night", 1.0),
    "room-night": ("room-night", 1.0),
    "room-nights": ("room-night", 1.0),
    "room night": ("room-night", 1.0),
    "room nights": ("room-night", 1.0),
    "hotel night": ("room-night", 1.0),
    "hotel nights": ("room-night", 1.0),
    "stay night": ("room-night", 1.0),
    "stay nights": ("room-night", 1.0),

    # Homeworking -> hour
    "hour": ("hour", 1.0),
    "hours": ("hour", 1.0),
    "hr": ("hour", 1.0),
    "hrs": ("hour", 1.0),
    "working hour": ("hour", 1.0),
    "working hours": ("hour", 1.0),
    "work hour": ("hour", 1.0),
    "work hours": ("hour", 1.0),
    "fte working hour": ("hour", 1.0),
    "per fte working hour": ("hour", 1.0),
}


def _normalize_unit_key(unit_str: str) -> str:
    if not unit_str:
        return ""
    raw = str(unit_str).strip().lower()
    raw = re.sub(r"\([^)]*\)", " ", raw)
    raw = re.sub(r"^(?:in|approx\.?|about)\s+", "", raw)
    cleaned = re.sub(r"[._]+", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


_MONTH_NAME_RE = re.compile(
    r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\s\-/]*\d{2,4}$",
    re.IGNORECASE,
)
_ISO_YEAR_MONTH_RE = re.compile(r"^(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])$")
_ACCOUNTING_NEG_RE = re.compile(r"^\s*\(\s*(\d[\d,.\s]*)\s*\)\s*([A-Za-z/\- ]*)$")
_MULT_EXPR_RE = re.compile(r"^\s*(\d[\d,.]*)\s*[xX×*]\s*(\d[\d,.]*)\s*([A-Za-z/\- ]*)$")


def _parse_locale_number(num_str: str) -> float:
    """Parse international numeric strings including EU decimal commas ('12,5'), EU thousands ('1.234,5'),
    US/IN comma grouping ('1,740', '1,25,000'), and space grouping ('2 500').
    """
    s = re.sub(r"[\s\u00a0]+", "", str(num_str).strip())
    if not s:
        raise ValueError("empty number")
    if "," in s and "." in s:
        # Whichever separator appears last is the decimal separator
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts) == 2 and len(parts[1]) != 3:
            # EU decimal comma e.g. '12,5' or '0,75'
            s = s.replace(",", ".")
        elif len(parts) == 2 and len(parts[1]) == 3 and parts[0].lstrip("+-").isdigit():
            # Ambiguous e.g. '1,740' -> thousands separator
            s = s.replace(",", "")
        else:
            s = s.replace(",", "")
    return float(s)


def convert_unit_with_meta(
    raw_value,
    raw_unit: str = "",
    header_unit_hint: str = "",
    category: str = "",
) -> tuple[float | None, str | None, str | None, str | None]:
    """Parse numeric value + unit and convert via UNIT_MASTER.
    Returns (standard_value, standard_unit, original_unit, error_reason).
    """
    if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)):
        return None, None, None, "Missing numeric activity value"

    val_str = str(raw_value).strip()
    if not val_str or val_str.lower() in {"nan", "none", "null", "-", "na", "n/a"}:
        return None, None, None, "Missing numeric activity value"

    # Reject date/period strings in quantity columns (e.g. '2026-04', 'Apr-26') before range matching
    if _ISO_YEAR_MONTH_RE.match(val_str) or _MONTH_NAME_RE.match(val_str):
        return None, None, None, f"Date or period value '{val_str}' is not a numeric quantity"

    # Strip leading approximation markers like '~450' or 'approx 450'
    cleaned_val_str = re.sub(r"^\s*(?:~|approx\.?|about)\s*", "", val_str, flags=re.IGNORECASE)

    # Accounting negative format: '(120)' -> -120 -> requires review
    acct_neg = _ACCOUNTING_NEG_RE.match(cleaned_val_str)
    mult_match = _MULT_EXPR_RE.match(cleaned_val_str)
    range_match = re.match(
        r"^\s*([+-]?\d[\d,. ]*)\s*[-–]\s*([+-]?\d[\d,. ]*)\s*([A-Za-z/\- ]*)$",
        cleaned_val_str,
    )
    plus_match = re.match(r"^\s*([+-]?\d[\d,. ]*)\s*\+\s*([A-Za-z/\- ]*)$", cleaned_val_str)

    if acct_neg:
        try:
            numeric_val = -abs(_parse_locale_number(acct_neg.group(1)))
        except ValueError:
            return None, None, None, f"Invalid number '{val_str}'"
        inline_unit_raw = acct_neg.group(2)
    elif mult_match:
        try:
            a = _parse_locale_number(mult_match.group(1))
            b = _parse_locale_number(mult_match.group(2))
            numeric_val = a * b
        except ValueError:
            return None, None, None, f"Invalid multiplication expression '{val_str}'"
        inline_unit_raw = mult_match.group(3)
    elif range_match:
        try:
            lo = _parse_locale_number(range_match.group(1))
            hi = _parse_locale_number(range_match.group(2))
            numeric_val = (lo + hi) / 2.0
        except ValueError:
            return None, None, None, f"Invalid range '{val_str}'"
        inline_unit_raw = range_match.group(3)
    elif plus_match:
        try:
            numeric_val = _parse_locale_number(plus_match.group(1))
        except ValueError:
            return None, None, None, f"Invalid number '{val_str}'"
        inline_unit_raw = plus_match.group(2)
    else:
        # Match space-grouped thousands ('2 500'), EU decimals ('1.234,5', '12,5'), scientific ('1.03e-1'), and trailing unit
        match = re.search(
            r"([+-]?\d{1,3}(?:[\s\u00a0]\d{3})+(?:[.,]\d+)?|[+-]?\d[\d.,]*(?:[eE][+-]?\d+)?)\s*([A-Za-z/\- ]*)",
            cleaned_val_str,
        )
        if not match:
            return None, None, None, f"Could not parse numeric value from '{val_str}'"
        try:
            numeric_val = _parse_locale_number(match.group(1))
        except ValueError:
            return None, None, None, f"Invalid number '{val_str}'"
        inline_unit_raw = match.group(2)

    if numeric_val < 0:
        return None, None, None, f"Negative activity value ({numeric_val}) requires review"

    inline_unit = _normalize_unit_key(inline_unit_raw)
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
        return None, None, chosen_unit, f"Unrecognized unit '{chosen_unit}' not in Unit Master"

    std_unit, multiplier = UNIT_MASTER[chosen_unit]
    std_val = round(numeric_val * multiplier, 4)
    return std_val, std_unit, chosen_unit, None


def clean_and_convert_unit(
    raw_value,
    raw_unit: str = "",
    header_unit_hint: str = "",
    category: str = "",
) -> tuple[float | None, str | None, str | None]:
    """Parse numeric value + unit and convert via UNIT_MASTER.
    Returns (standard_value, standard_unit, error_reason).
    """
    std_val, std_unit, _orig_unit, err = convert_unit_with_meta(
        raw_value, raw_unit=raw_unit, header_unit_hint=header_unit_hint, category=category
    )
    return std_val, std_unit, err


def clean_date(raw_date) -> str | None:
    """Safely parse varied date formats into YYYY-MM-DD for PostgreSQL DATE column."""
    if raw_date is None:
        return None
    txt = str(raw_date).strip()
    if not txt or txt.lower() in {"nan", "none", "nat", ""}:
        return None
    # Quarter labels like 'Q1 FY26' are not single calendar dates
    if re.match(r"^q[1-4]\b", txt, flags=re.IGNORECASE):
        return None
    # 8-digit compact YYYYMMDD (e.g. '20260403')
    if re.fullmatch(r"\d{8}", txt):
        try:
            dt = pd.to_datetime(txt, format="%Y%m%d", errors="raise")
            return dt.strftime("%Y-%m-%d")
        except Exception:
            return None
    # Excel serial date integer (roughly 1982..2119)
    if re.fullmatch(r"\d{5}", txt):
        serial = int(txt)
        if 30000 <= serial <= 80000:
            try:
                dt = pd.Timestamp("1899-12-30") + pd.Timedelta(days=serial)
                return dt.strftime("%Y-%m-%d")
            except Exception:
                return None
    # Month-Year strings (e.g. 'Apr-25', 'Jun-24', 'April 2025', '2026-04')
    for fmt in ("%b-%y", "%b %y", "%B-%y", "%B %y", "%b-%Y", "%b %Y", "%B-%Y", "%B %Y", "%Y-%m"):
        try:
            dt = pd.to_datetime(txt, format=fmt, errors="raise")
            return dt.strftime("%Y-%m-01")
        except Exception:
            continue
    # Airline compact date e.g. '03APR26' or '12APR2026'
    for fmt in ("%d%b%y", "%d%b%Y"):
        if re.fullmatch(r"\d{2}[A-Za-z]{3}\d{2,4}", txt):
            try:
                dt = pd.to_datetime(txt, format=fmt, errors="raise")
                return dt.strftime("%Y-%m-%d")
            except Exception:
                pass
    order = (False, True) if re.match(r"^\d{4}[-/]", txt) else (True, False)
    for dayfirst in order:
        try:
            dt = pd.to_datetime(txt, dayfirst=dayfirst, errors="raise")
            if pd.notna(dt) and dt.year >= 1900:
                return dt.strftime("%Y-%m-%d")
        except Exception:
            continue
    return None
