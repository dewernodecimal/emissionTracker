"""PII Redaction & Masking Layer Before Any Data Is Sent to External Gemini AI."""
import re
import pandas as pd

PII_COLUMN_KEYWORDS = {
    "name", "full name", "first name", "last name", "employee", "employee name",
    "emp id", "employee id", "emp code", "emp no", "employee number", "staff",
    "staff code", "badge", "badge no", "passenger", "passenger name", "pax",
    "pax name", "traveller", "traveller emp code", "guest", "driver", "attendee",
    "email", "e mail", "mail", "phone", "mobile", "contact", "tel",
    "passport", "pan", "aadhaar", "ssn", "national id",
    "address", "home address", "residence", "pincode", "zip", "postal",
    "pnr", "ticket no", "ticket number", "booking id", "booking ref",
    "cab regn", "cab reg", "vehicle no", "vehicle regn", "license plate",
    "department", "dept", "manager", "supervisor", "vendor", "supplier", "contractor",
}

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s\-]?)?(?:\(\d{2,5}\)[\s\-]?|\d{3,5}[\s\-])\d{3,5}(?:[\s\-]\d{3,5})?(?!\d)"
)
VEHICLE_REG_RE = re.compile(r"\b[A-Z]{2}\d{1,2}[A-Z]{1,3}\d{3,4}\b")
EMP_CODE_RE = re.compile(r"\b(?:EMP|STF|PAX|USR|ID)[\-_]?\d{2,8}\b", re.IGNORECASE)
TITLED_NAME_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b")
LABELLED_PII_RE = re.compile(
    r"((?:employee|passenger|traveller|name|guest|driver|staff|manager|email|department|dept)\s*[:\-]\s*)([^\n,;]+)",
    re.IGNORECASE,
)


def _norm_col(col_name: str) -> str:
    cleaned = re.sub(r"[_\-/().,:;]+", " ", str(col_name).lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_pii_column(col_name: str) -> bool:
    norm = _norm_col(col_name)
    if not norm:
        return False
    if norm in PII_COLUMN_KEYWORDS:
        return True
    tokens = set(norm.split())
    if tokens & {"email", "passport", "phone", "mobile", "pincode", "pnr", "aadhaar", "ssn"}:
        return True
    if ("emp" in tokens or "employee" in tokens or "passenger" in tokens or "pax" in tokens) and (
        tokens & {"name", "id", "code", "no", "number", "mail"} or len(tokens) == 1
    ):
        return True
    if "name" in tokens and not (tokens & {"route", "train", "airline", "category", "stream", "source", "file"}):
        return True
    return False


def mask_text_for_gemini(text: str) -> str:
    """Redact emails, phone numbers, vehicle plates, employee IDs, and labelled names from free text."""
    if not text:
        return ""
    out = str(text)
    out = EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = VEHICLE_REG_RE.sub("[REDACTED_PLATE]", out)
    out = EMP_CODE_RE.sub("[REDACTED_ID]", out)
    out = TITLED_NAME_RE.sub("[REDACTED_PERSON]", out)
    out = LABELLED_PII_RE.sub(r"\1[REDACTED]", out)
    out = PHONE_RE.sub("[REDACTED_PHONE]", out)
    return out


def mask_dataframe_for_gemini(df: pd.DataFrame, max_rows: int = 20) -> pd.DataFrame:
    """Return a PII-redacted sample copy of a DataFrame safe for external LLM classification/mapping."""
    if df is None or df.empty:
        return pd.DataFrame()
    sample = df.head(max_rows).copy()
    for col in sample.columns:
        if is_pii_column(str(col)):
            sample[col] = "[REDACTED]"
        else:
            sample[col] = sample[col].apply(
                lambda v: "" if pd.isna(v) else mask_text_for_gemini(str(v))
            )
    return sample
