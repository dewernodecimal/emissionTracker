"""Pytest Bootstrap: Enforces Isolated Test Database Before Any App Module Connects."""
import os

os.environ["CARBON_TRACKER_TESTING"] = "1"

from dotenv import load_dotenv

load_dotenv(".env")

from app.database import activate_test_database

activate_test_database()
