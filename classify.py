from google import genai          # Google Gemini library
import time                       # for retry waits
import os                         # to read environment variables
import json                       # to parse the structured JSON response from Gemini
from dotenv import load_dotenv    # to load the .env file

load_dotenv()   # reads the .env file and loads the variables into the environment

# API key is now read from .env file — never hardcoded here
API_KEY = os.getenv("GEMINI_API_KEY")

client = genai.Client(api_key=API_KEY)   # connect to Google's servers


def classify_dataset(df):


    #take only the first 5 rows 
    sample = df.head(5)

    #convert the dataframe to plain text so Gemini can read it like a table
    sample_text = sample.to_string(index=False)

    # get just the column names as a comma-separated string
    column_names = ", ".join(df.columns.tolist())


    # prompt for gemini — asks for categories AND a reason, returned as JSON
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

    # send the prompt to Gemini — retry up to 3 times if the server is busy
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",    # the model to use
                contents=prompt
            )
            break    # if it worked, exit the retry loop

        except Exception as e:
            if attempt < 2:                           # if we still have retries left
                time.sleep(3)                         # wait 3 seconds before trying again
            else:
                raise e                               # on the 3rd failure, give up and raise the error

    # pull the raw text out of the response
    raw = response.text.strip()

    # Gemini sometimes wraps JSON in markdown code fences — strip them if present
    if raw.startswith("```"):
        raw = raw.split("```")[1]          # grab content between the fences
        if raw.startswith("json"):
            raw = raw[4:]                  # remove the word "json" at the start
        raw = raw.strip()

    # parse the JSON response into a Python dict
    try:
        parsed = json.loads(raw)
        categories_raw = parsed.get("categories", "Unknown")
        reason         = parsed.get("reason", "No reason provided.")
    except json.JSONDecodeError:
        # if Gemini didn't return valid JSON, fall back gracefully
        categories_raw = "Unknown"
        reason         = "Could not parse AI response."

    # validate the categories — keep only known values
    valid = {"Travel", "Commute", "Waste", "Unknown"}
    parts   = [p.strip().capitalize() for p in categories_raw.split(",")]
    matched = [p for p in parts if p in valid]

    if not matched:
        return {"categories": "Unknown", "reason": reason}

    return {
        "categories": ", ".join(matched),   # e.g. "Travel" or "Travel, Waste"
        "reason":     reason                # one-sentence explanation from Gemini
    }
