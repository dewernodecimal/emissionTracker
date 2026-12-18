"""Gemini 2.5 Flash Fallback Classifier & Narrative Extractor (With Hard Timeouts, PII Masking & Opt-Out)."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import json
import time
import pandas as pd
from google import genai
from google.genai import types
from app.config import (
    GEMINI_API_KEY,
    GEMINI_DATA_SHARING_ENABLED,
    GEMINI_TIMEOUT_SECONDS,
)
from app.logger import get_logger, increment_metric
from app.services.pii_masker import mask_dataframe_for_gemini, mask_text_for_gemini

_log = get_logger("gemini")
_gemini_client = None
_gemini_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="gemini_call")


def is_gemini_allowed(allow_gemini: bool = True) -> bool:
    return bool(allow_gemini and GEMINI_DATA_SHARING_ENABLED and GEMINI_API_KEY)


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        http_opts = types.HttpOptions(timeout=GEMINI_TIMEOUT_SECONDS * 1000)
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY, http_options=http_opts)
    return _gemini_client


def call_gemini_with_timeout(prompt: str, timeout_sec: int = GEMINI_TIMEOUT_SECONDS) -> str:
    """Execute a Gemini generate_content call with a hard wall-clock timeout and zero multi-minute retries."""
    client = _get_gemini_client()

    def _invoke():
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
        )
        return (resp.text or "").strip()

    for attempt in range(2):
        increment_metric("gemini_calls_total")
        future = _gemini_executor.submit(_invoke)
        try:
            return future.result(timeout=timeout_sec)
        except FuturesTimeoutError as exc:
            future.cancel()
            increment_metric("gemini_timeouts_or_errors_total")
            _log.warning("Gemini request timed out after %ss (attempt %s).", timeout_sec, attempt + 1)
            raise TimeoutError(f"Gemini request exceeded {timeout_sec}s timeout.") from exc
        except Exception as exc:
            increment_metric("gemini_timeouts_or_errors_total")
            err_str = str(exc)
            # Never block on 429 quota or auth failures; fail fast immediately
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str or "401" in err_str or "403" in err_str or attempt == 1:
                _log.warning("Gemini call failed fast (%s): %s", type(exc).__name__, err_str[:200])
                raise
            time.sleep(0.3)
    return ""


def _strip_json_fences(raw: str) -> str:
    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()
    return cleaned


def classify_with_gemini_fallback(df: pd.DataFrame, allow_gemini: bool = True) -> dict:
    """Fallback to Gemini 2.5 Flash (with PII redacted) when trained ML confidence is below 70%."""
    if not is_gemini_allowed(allow_gemini):
        raise RuntimeError("Gemini AI data sharing is disabled by configuration or user opt-out.")

    row_limit = 20 if list(df.columns) == ["document_text"] else 5
    masked_sample = mask_dataframe_for_gemini(df, max_rows=row_limit)
    sample_text = masked_sample.to_string(index=False)
    column_names = ", ".join(str(c) for c in df.columns.tolist())

    prompt = f"""
You are a carbon emission data classifier.

A company has uploaded a data file (personal identifiers redacted). Look at the column names and sample rows,
then decide which Scope 3 categories this data belongs to:
- "Travel"  -> Category 6 Business Travel: flights, hotels, trains, rental cars
- "Commute" -> Category 7 Employee Commuting: daily work travel by car, bus, metro, two-wheeler, bike, WFH
- "Waste"   -> Category 5 Waste Generated in Operations: landfill, recycling, composting, incineration

Column names:
{column_names}

First few rows (PII redacted):
{sample_text}

Rules:
- If the file contains ONE category, set "categories" to that word (e.g. "Travel").
- If the file mixes multiple categories, set "categories" comma-separated (e.g. "Travel, Commute").
- If it is not Scope 3 Cat 5/6/7 activity data, set "categories" to "Unknown".
- Set "confidence" between 0.0 and 1.0.
- In "reason", write ONE concise sentence citing the columns or values that drove your decision.

Reply ONLY with valid JSON (no markdown fences):
{{"categories": "Travel", "confidence": 0.92, "reason": "Columns like flight_number and destination indicate business travel data."}}
"""

    raw = _strip_json_fences(call_gemini_with_timeout(prompt))
    try:
        parsed = json.loads(raw)
        categories_raw = str(parsed.get("categories", "Unknown"))
        reason = str(parsed.get("reason", "No reason provided."))
        conf_val = float(parsed.get("confidence", 0.90))
    except (json.JSONDecodeError, ValueError, TypeError):
        categories_raw = "Unknown"
        reason = "Could not parse AI response."
        conf_val = 0.0

    valid = {"Travel", "Commute", "Waste", "Unknown"}
    parts = [p.strip().capitalize() for p in categories_raw.split(",")]
    matched = [p for p in parts if p in valid]
    if not matched:
        return {"categories": "Unknown", "confidence": round(conf_val, 3), "reason": reason}

    return {
        "categories": ", ".join(matched),
        "confidence": round(conf_val, 3),
        "reason": reason,
    }


def extract_structured_table_from_text(paragraphs: list[str], allow_gemini: bool = True) -> dict:
    """Use Gemini 2.5 Flash (with PII redacted) to turn narrative Word paragraphs into structured Scope 3 rows."""
    if not is_gemini_allowed(allow_gemini):
        return {
            "categories": "Unknown",
            "confidence": 0.0,
            "reason": "Narrative Word extraction skipped because Gemini AI data sharing is disabled.",
            "rows": [],
        }

    doc_text = "\n".join(mask_text_for_gemini(p) for p in paragraphs[:40])
    prompt = f"""
You are an ESG Scope 3 carbon accounting data extractor.

Read the following PII-redacted Word document text. Extract every concrete Scope 3 emission activity
(Category 5 Waste, Category 6 Business Travel, Category 7 Employee Commuting) into structured rows.

Document text:
{doc_text}

Extraction rules:
1. Create ONE row per distinct activity (e.g., if a person took a flight AND stayed 2 nights at a hotel, output 2 rows: one for the flight in km, one for hotel_stay in room-night).
2. If a sentence gives an aggregated commute group (e.g., "14 employees commuted daily by Metro (~18 km one way) for 22 days"), compute total distance: 14 * (18 * 2 round-trip) * 22 = 11088, unit "km".
3. Use standardized activity_type keywords where applicable:
   - Travel: "flight", "train", "rental_car", "hotel_stay"
   - Commute: "metro", "bus", "car_petrol", "car_diesel", "car_ev", "two_wheeler", "bike"
   - Waste: "wet food waste", "mixed office trash", "paper cardboard", etc., and put the disposal method ("compost", "landfill", "recycled", "incineration") in "Disposal Method".
4. If the document is only a policy/memo with NO quantifiable activity quantities, return "rows": [] and "categories": "Unknown".

Reply ONLY with valid JSON in this exact structure (no markdown fences):
{{
  "categories": "Travel, Commute, Waste",
  "confidence": 0.94,
  "reason": "One short sentence explaining the detected Scope 3 activities.",
  "rows": [
    {{
      "Activity Type": "flight",
      "Disposal Method": "",
      "Quantity": 1150,
      "Unit": "km",
      "Date": "2026-11-12"
    }}
  ]
}}
"""
    try:
        raw = _strip_json_fences(call_gemini_with_timeout(prompt))
        parsed = json.loads(raw)
    except Exception as exc:
        _log.warning("Narrative Word extraction via Gemini failed: %s", exc)
        return {"categories": "Unknown", "confidence": 0.0, "reason": "Could not parse narrative text.", "rows": []}

    categories_raw = str(parsed.get("categories", "Unknown"))
    valid = {"Travel", "Commute", "Waste", "Unknown"}
    parts = [p.strip().capitalize() for p in categories_raw.split(",")]
    matched = [p for p in parts if p in valid]
    cats_clean = ", ".join(matched) if matched else "Unknown"

    try:
        conf_val = round(float(parsed.get("confidence", 0.92)), 3)
    except (ValueError, TypeError):
        conf_val = 0.92

    return {
        "categories": cats_clean,
        "confidence": conf_val,
        "reason": str(parsed.get("reason", "Extracted structured activities from narrative document.")),
        "rows": parsed.get("rows") or [],
    }


def resolve_unmapped_rows_with_gemini(
    unmapped_items: list[dict],
    valid_keys_by_cat: dict[str, list[str]],
    allow_gemini: bool = True,
) -> dict[int, str | None]:
    """Send only PII-redacted activity descriptions (never employee names/departments) to Gemini 2.5 Flash."""
    if not unmapped_items or not is_gemini_allowed(allow_gemini):
        return {}

    sanitized_items = [
        {
            "idx": item["idx"],
            "category": item["category"],
            "activity_text": mask_text_for_gemini(item.get("activity_text", "")),
            "unit": item.get("unit"),
        }
        for item in unmapped_items[:40]
    ]

    prompt = f"""
You are mapping ambiguous corporate Scope 3 activity descriptions to official emission factor keys.

Valid emission factor keys by category:
{json.dumps(valid_keys_by_cat, indent=2)}

Unmapped records to resolve:
{json.dumps(sanitized_items, indent=2)}

Rules:
- For each item's "idx", choose the single best matching factor key from the valid list for its category and unit.
- Ensure unit compatibility: 'km' or 'passenger-km' only for distance rows, 'kg' only for mass/waste rows, 'room-night' for lodging, 'hour' for homeworking hours.
- If the description is gibberish, missing, or cannot map to any valid key, set its value to null so it goes to human review.
- Reply ONLY with valid JSON mapping stringified idx -> factor_key or null, e.g.: {{"0": "recycling_plastics", "1": null}}
"""
    try:
        raw = _strip_json_fences(call_gemini_with_timeout(prompt))
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return {}
        all_valid = {k for keys in valid_keys_by_cat.values() for k in keys}
        resolved = {}
        for k_str, val in parsed.items():
            try:
                idx_int = int(k_str)
            except ValueError:
                continue
            resolved[idx_int] = str(val) if (val and str(val) in all_valid) else None
        return resolved
    except Exception as exc:
        _log.warning("Row-level Gemini activity resolution skipped due to error/timeout: %s", exc)
        return {}
