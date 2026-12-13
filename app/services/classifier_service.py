import os
import time
import json
import joblib
from google import genai
from app.config import GEMINI_API_KEY
from app.ml.train_classifier import train_and_save

CONFIDENCE_THRESHOLD = 0.55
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
    """Run the trained ML classifier on headers + sample rows. Returns (categories, confidence, reason)."""
    model = _get_ml_model()
    classes = list(model.classes_)

    row_limit = 20 if list(df.columns) == ["document_text"] else 15
    sample = df.head(row_limit).fillna("")
    col_text = " ".join(str(c) for c in df.columns.tolist())

    # Check each row individually so mixed-category datasets can detect multiple categories
    detected = []
    confidences = []
    for _, row in sample.iterrows():
        row_str = f"{col_text} " + " ".join(str(v) for v in row.values)
        probs = model.predict_proba([row_str])[0]
        best_idx = probs.argmax()
        best_prob = float(probs[best_idx])
        best_cat = classes[best_idx]
        confidences.append(best_prob)
        if best_prob >= CONFIDENCE_THRESHOLD and best_cat not in detected:
            detected.append(best_cat)

    # Also evaluate the combined text of headers + first 5 rows
    combined_text = f"{col_text} " + sample.head(5).to_string(index=False)
    combined_probs = model.predict_proba([combined_text])[0]
    top_idx = combined_probs.argmax()
    top_prob = float(combined_probs[top_idx])
    top_cat = classes[top_idx]

    if not detected and top_prob >= CONFIDENCE_THRESHOLD:
        detected = [top_cat]

    max_conf = max([top_prob] + confidences) if confidences else top_prob

    if detected and max_conf >= CONFIDENCE_THRESHOLD:
        cats_str = ", ".join(detected)
        reason = f"Trained ML classifier matched '{cats_str}' with {max_conf:.0%} confidence (threshold {CONFIDENCE_THRESHOLD:.0%})."
        return cats_str, max_conf, reason

    return "Unknown", max_conf, f"ML confidence too low ({max_conf:.0%} < {CONFIDENCE_THRESHOLD:.0%}); falling back to Gemini."


def _classify_with_gemini(df):
    """Fallback to Gemini 2.5 Flash when the trained ML model's confidence is below threshold."""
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
                contents=prompt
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
        return {"categories": "Unknown", "reason": f"[Gemini Fallback] {reason}"}

    return {
        "categories": ", ".join(matched),
        "reason": f"[Gemini Fallback] {reason}",
    }


def classify_dataset(df):
    """Classify using the trained ML model first; fall back to Gemini only if confidence < threshold."""
    cats, conf, ml_reason = _classify_with_ml(df)
    if cats != "Unknown":
        return {"categories": cats, "reason": ml_reason}

    # Confidence was below threshold — fall back to Gemini
    return _classify_with_gemini(df)
