# Scope 3 Carbon Emission Tracker

Enterprise ESG platform for ingesting multi-format operational files (CSV, Excel, Word), classifying Scope 3 emissions with a custom trained ML pipeline + Gemini 2.5 Flash fallback, standardizing units, calculating CO₂e against official EPA & UK DEFRA factors, and routing unmatched records to an interactive Review List.

## Scope Coverage
- **Category 5:** Waste Generated in Operations
- **Category 6:** Business Travel (flights, rail, rental cars, hotel stays)
- **Category 7:** Employee Commuting (round-trip × working days normalization)

## Project Structure
```text
app/
├── main.py                        # Streamlit ESG Platform UI
├── api.py                         # FastAPI application & OpenAPI/Swagger setup
├── config.py                      # Environment variables & constants
├── database.py                    # Auto-DB provisioning, SQLAlchemy 2.0 engine & session factory
├── models.py                      # SQLAlchemy 2.0 declarative ORM models (all 9 tables & indexes)
├── schemas.py                     # Centralized Pydantic request/response DTOs
├── init_db.py                     # Automatic ORM schema creation (Base.metadata.create_all) & factor seeder
├── ml/
│   ├── scope3_classifier.py       # Custom file-to-table parser & hybrid TF-IDF classifier
│   └── scope3_model.joblib        # Trained 4-class Scope 3 model bundle
├── routes/
│   ├── deps.py                    # JWT Bearer authentication & Admin role guards
│   ├── auth.py                    # /auth/signup, /auth/login, /auth/me
│   ├── uploads.py                 # /uploads/preview-tables, /uploads/classify-only, /uploads/ingest
│   ├── batches.py                 # /batches, /batches/{id}, /batches/{id}/activities, DELETE
│   ├── emissions.py               # /emissions, /emissions/summary, /emissions/{id}
│   ├── review.py                  # /review, /review/summary, /review/{id}, /resolve, DELETE
│   ├── dashboard.py               # /dashboard/kpis, /dashboard/by-category, /dashboard/recent-uploads
│   ├── factors.py                 # Admin /factors, /factors/logs, /factors/{id}, PUT
│   └── system.py                  # / and /health
└── services/
    ├── auth_service.py            # PBKDF2 password hashing, JWT tokens, session store
    ├── table_service.py           # Multi-sheet / multi-table extraction & classification
    ├── classifier_service.py      # Gemini 2.5 Flash fallback & narrative Word extractor
    ├── column_mapper.py           # Fuzzy header matching, wide-table unpivoting & Gemini fallback
    ├── unit_converter.py          # Deterministic UNIT_MASTER conversions & date normalization
    ├── calculation_service.py     # Factor lookup, CO₂e math, hotel/commute multipliers & Review List
    ├── api_client.py              # JWT Bearer client routing all Streamlit pages through FastAPI
    └── db_service.py              # Role-isolated PostgreSQL queries & factor audit logging
```

## Setup & Run
1. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your credentials:
   ```env
   DATABASE_URL=postgresql://postgres:your_password@localhost:5432/carbon_tracker
   GEMINI_API_KEY=your_gemini_api_key
   JWT_SECRET=your_random_jwt_secret
   ```
3. Initialize PostgreSQL database, ORM tables, and seed 66 official EPA/DEFRA/WARM factors (also runs automatically on startup — even creates the PostgreSQL database itself if missing):
   ```powershell
   python -m app.init_db
   ```
4. Launch the Streamlit UI:
   ```powershell
   streamlit run app/main.py
   ```
5. Launch the FastAPI Swagger server:
   ```powershell
   uvicorn app.api:app --reload
   ```
   Open `http://127.0.0.1:8000/docs` to test JWT-authenticated REST endpoints.
