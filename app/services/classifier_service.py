import os
import time
import json
import joblib
from google import genai
from app.config import GEMINI_API_KEY
from app.ml.train_classifier import train_and_save, normalize_text

CONFIDENCE_THRESHOLD = 0.85
MODEL_PATH = os.path.join(os.path.dirname(__file__), "..", "ml", "scope3_classifier.joblib")

_ml_model = None
_gemini_client = None


def _get_ml_model():
    """Load the trained scikit-learn classifier (trains it if missing)."""
    global _ml_model
    if _ml_model is None:
        if os.path.exists(MODEL_PATH):
            _ml_model = joblib.load(MODEL_PATH)
        else:
            _ml_model = train_and_save(MODEL_PATH)
    return _ml_model


def _classify_with_ml(df):
    """Run the trained ML classifier (>=85% confidence gate). Returns (categories, confidence, reason)."""
    # Guard against datasets where all data cells are empty/NaN
    non_empty_df = df.dropna(how="all")
    if non_empty_df.empty:
        return "Unknown", 0.0, "Dataset contains only null/empty rows."

    model = _get_ml_model()
    classes = [str(c) for c in model.classes_]
    valid_esg = {"Travel", "Commute", "Waste"}

    col_text = normalize_text(" ".join(str(c) for c in df.columns.tolist()))
    sample = non_empty_df.head(40).fillna("")

    # 1. Whole-table prediction (headers + first 15 non-empty rows)
    table_body = " ".join(
        " ".join(str(v) for v in row.values if str(v).strip())
        for _, row in sample.head(15).iterrows()
    )
    combined_str = normalize_text(f"{col_text} {col_text} {table_body}")
    table_probs = model.predict_proba([combined_str])[0]
    top_idx = table_probs.argmax()
    top_prob = float(table_probs[top_idx])
    top_cat = classes[top_idx]

    # 2. Row-by-row inspection (without diluting rows with mixed headers) to catch multi-category files
    row_cat_max = {}
    for _, row in sample.iterrows():
        vals = [str(v) for v in row.values if str(v).strip()]
        if not vals:
            continue
        row_only_str = normalize_text(" ".join(vals))
        probs = model.predict_proba([row_only_str])[0]
        r_idx = probs.argmax()
        r_prob = float(probs[r_idx])
        r_cat = classes[r_idx]
        if r_cat in valid_esg and r_prob >= CONFIDENCE_THRESHOLD:
            row_cat_max[r_cat] = max(row_cat_max.get(r_cat, 0.0), r_prob)

    # Order detected categories consistently
    ordered_cats = [c for c in ["Travel", "Commute", "Waste"] if c in row_cat_max]

    # Single-category dataset where headers + rows together pass >= 85%
    if top_cat in valid_esg and top_prob >= CONFIDENCE_THRESHOLD:
        if len(ordered_cats) <= 1:
            return (
                top_cat,
                top_prob,
                f"Trained ML classifier matched '{top_cat}' with {top_prob:.1%} confidence (threshold {CONFIDENCE_THRESHOLD:.0%}).",
            )

    # Multi-category (or strong row-level) match where each detected category passed >= 85%
    if ordered_cats:
        avg_conf = sum(row_cat_max[c] for c in ordered_cats) / len(ordered_cats)
        if avg_conf >= CONFIDENCE_THRESHOLD:
            cats_str = ", ".join(ordered_cats)
            return (
                cats_str,
                avg_conf,
                f"Trained ML classifier matched '{cats_str}' with {avg_conf:.1%} confidence (threshold {CONFIDENCE_THRESHOLD:.0%}).",
            )

    # Out-of-scope dataset confidently rejected by the ML model's 'Unknown' class
    if top_cat == "Unknown" and top_prob >= CONFIDENCE_THRESHOLD and not ordered_cats:
        return "Unknown_Confident", top_prob, (
            f"Trained ML classifier identified non-ESG / out-of-scope data with {top_prob:.1%} confidence."
        )

    return "Fallback", top_prob, f"ML confidence ({top_prob:.1%}) below {CONFIDENCE_THRESHOLD:.0%} threshold; falling back to Gemini."


def _classify_with_gemini(df):
    """Fallback to Gemini 2.5 Flash when the trained ML model's confidence is below 85%."""
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)

    row_limit = 20 if list(df.columns) == ["document_text"] else 5
    sample = df.head(row_limit)
    sample_text = sample.to_string(index=False)
    column_names = ", ".join(df.columns.tolist())

    prompt = f"""
You are a carbon emission data classifier.

A company has uploaded a data file. Your job is to look at the column names
and a few sample rows, then decide which categories this data belongs to.

The possible categories are:
- "Travel"  → data about business trips: flights, hotels, trains, rental cars
- "Commute" → data about employees travelling to/from work: cars, buses, metro, bikes
- "Waste"   → data about waste disposal: landfill, recycling, composting, incineration

Here are the column names from the file:
{column_names}

Here are the first few rows of data:
{sample_text}

Rules:
- If the file contains only ONE type of data, set "categories" to that one word. Example: "Travel"
- If the file contains a MIX of multiple types, set "categories" to all that apply, comma-separated. Example: "Travel, Commute"
- If you cannot tell at all, set "categories" to "Unknown"
- In "reason", write ONE short sentence explaining what columns or values led to your decision.

Reply ONLY with valid JSON in this exact format, no markdown, no extra text:
{{"categories": "Travel", "reason": "Columns like flight_number and destination indicate business travel data."}}
"""

    for attempt in range(3):
        try:
            response = _gemini_client.models.generate_content(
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
        categories_raw = parsed.get("categories", "Unknown")
        reason = parsed.get("reason", "No reason provided.")
    except json.JSONDecodeError:
        categories_raw = "Unknown"
        reason = "Could not parse AI response."

    valid = {"Travel", "Commute", "Waste", "Unknown"}
    parts = [p.strip().capitalize() for p in categories_raw.split(",")]
    matched = [p for p in parts if p in valid]

    if not matched:
        return {"categories": "Unknown", "reason": reason}

    return {
        "categories": ", ".join(matched),
        "reason": reason,
    }


def classify_with_gemini_fallback(df):
    """Public wrapper for Gemini 2.5 Flash fallback when ML confidence is below threshold."""
    return _classify_with_gemini(df)


def classify_dataset(df):
    """Classify using the trained ML model (>=85% confidence); fall back to Gemini if uncertain."""
    if df.dropna(how="all").empty:
        return {"categories": "Unknown", "reason": "Dataset contains no non-empty activity rows to classify."}

    cats, conf, ml_reason = _classify_with_ml(df)
    if cats in {"Travel", "Commute", "Waste"} or "," in cats:
        return {"categories": cats, "reason": ml_reason, "confidence": round(conf, 4)}

    if cats == "Unknown_Confident":
        return {"categories": "Unknown", "reason": ml_reason, "confidence": round(conf, 4)}

    # Confidence < 85% — fall back to Gemini
    return _classify_with_gemini(df)
