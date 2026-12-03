# AI-Powered Scope 3 Carbon Emission Tracker

Tracks Scope 3 emissions across:
- **Category 5:** Waste Generated in Operations
- **Category 6:** Business Travel
- **Category 7:** Employee Commuting

## Project Structure
```
internshipProject/
├── app/
│   ├── main.py                        # Streamlit entry point
│   ├── config.py                      # Environment variables & settings
│   ├── database.py                    # PostgreSQL connection setup
│   ├── models/                        # Database table definitions
│   ├── schemas/                       # Data validation schemas
│   └── services/
│       └── classifier_service.py      # Gemini AI dataset classifier
├── tests/                             # Automated tests
├── .env                               # Local secrets (not committed)
├── .gitignore
├── pyproject.toml
└── README.md
```

## Setup & Run
1. Install dependencies:
   ```powershell
   pip install -e .
   ```
2. Add your `GEMINI_API_KEY` and `DATABASE_URL` to `.env`.
3. Run the app from the project root:
   ```powershell
   streamlit run app/main.py
   ```
