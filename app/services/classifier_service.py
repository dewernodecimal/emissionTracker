"""Gemini 2.5 Flash Fallback Classifier & Unstructured Word Extractor.

Only invoked when:
1. The trained local ML classifier (app/ml/scope3_classifier.py) has confidence < 70%, OR
2. An uploaded Word (.docx) document has narrative paragraphs without structured tables.
"""
import json
import time
import pandas as pd
from google import genai
from app.config import GEMINI_API_KEY

_gemini_client = None


def _get_gemini_client():
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
    return _gemini_client


def classify_with_gemini_fallback(df: pd.DataFrame) -> dict:
    """Fallback to Gemini 2.5 Flash when the trained ML model's confidence is below 70%."""
    client = _get_gemini_client()
    row_limit = 20 if list(df.columns) == ["document_text"] else 5
    sample = df.head(row_limit)
    sample_text = sample.to_string(index=False)
    column_names = ", ".join(str(c) for c in df.columns.tolist())

    prompt = f"""
You are a carbon emission data classifier.

A company has uploaded a data file. Look at the column names and sample rows,
then decide which Scope 3 categories this data belongs to:
- "Travel"  → Category 6 Business Travel: flights, hotels, trains, rental cars
- "Commute" → Category 7 Employee Commuting: daily work travel by car, bus, metro, two-wheeler, bike, WFH
- "Waste"   → Category 5 Waste Generated in Operations: landfill, recycling, composting, incineration

Column names:
{column_names}

First few rows:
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

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
            )
            break
        except Exception as e:
            if attempt < 2:
                time.sleep(3)
            else:
                raise e

    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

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


def extract_structured_table_from_text(paragraphs: list[str]) -> dict:
    """Use Gemini 2.5 Flash to turn narrative Word paragraphs into structured Scope 3 activity rows."""
    client = _get_gemini_client()
    doc_text = "\n".join(paragraphs[:40])

    prompt = f"""
You are an ESG Scope 3 carbon accounting data extractor.

Read the following unstructured Word document text. Extract every concrete Scope 3 emission activity
(Category 5 Waste, Category 6 Business Travel, Category 7 Employee Commuting) into structured rows.

Document text:
{doc_text}

Extraction rules:
1. Create ONE row per distinct activity (e.g., if an employee took a flight AND stayed 2 nights at a hotel, output 2 rows: one for the flight in km, one for hotel_stay in room-night).
2. If a sentence gives an aggregated commute group (e.g., "14 employees commuted daily by Metro (~18 km one way) for 22 days"), compute total distance: 14 * (18 * 2 round-trip) * 22 = 11088, unit "km" (if days are mentioned in the commute paragraph, multiply employees * daily km * working days).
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
      "Employee / Entity": "Rohan Mehta",
      "Department": "Mumbai Office",
      "Activity Type": "flight",
      "Disposal Method": "",
      "Quantity": 1150,
      "Unit": "km",
      "Date": "2026-11-12"
    }}
  ]
}}
"""

    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
            )
            break
        except Exception as e:
            if attempt < 2:
                time.sleep(3)
            else:
                raise e

    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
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
) -> dict[int, str | None]:
    """Send only ambiguous/unmapped activity rows (with valid numeric values) to Gemini 2.5 Flash
    to match against official emission_factors.activity_type keys. Never does math.
    """
    if not unmapped_items or not GEMINI_API_KEY:
        return {}

    client = _get_gemini_client()
    prompt = f"""
You are mapping ambiguous corporate Scope 3 activity descriptions to official emission factor keys.

Valid emission factor keys by category (plus required unit type):
{json.dumps(valid_keys_by_cat, indent=2)}

Unmapped records to resolve:
{json.dumps(unmapped_items[:40], indent=2)}

Rules:
- For each item's "idx", choose the single best matching factor key from the valid list for its category and unit.
- Ensure unit compatibility: 'km' or 'passenger-km' only for distance rows, 'kg' only for mass/waste rows, 'room-night' for lodging, 'hour' for homeworking hours.
- If the description is gibberish (e.g. '???'), missing, or genuinely cannot map to any valid key, set its value to null so it goes to human review.
- Reply ONLY with valid JSON mapping stringified idx -> factor_key or null, e.g.: {{"0": "recycling_plastics", "1": null}}
"""
    for attempt in range(2):
        try:
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
            )
            raw = (resp.text or "").strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()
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
        except Exception:
            if attempt == 0:
                time.sleep(1.5)
    return {}
