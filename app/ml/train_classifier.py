import os
import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

# Training dataset covering column headers, activity descriptions, and real-world phrasing
TRAINING_DATA = [
    # Category 6: Business Travel
    ("flight_number origin destination airline ticket_cost cabin_class business_travel", "Travel"),
    ("booking_id departure_city arrival_city flight distance_km passenger_km", "Travel"),
    ("hotel_name check_in check_out room_nights hotel_stay city business_trip", "Travel"),
    ("rail_ticket train_number station departure arrival pnr business_travel", "Travel"),
    ("rental_car vehicle_type pickup_location dropoff_location travel_expense", "Travel"),
    ("FLIGHT Mumbai to Delhi IndiGo 1150 km Client pitch 2 nights hotel", "Travel"),
    ("Train Bengaluru to Chennai 350 km client visit", "Travel"),
    ("Airfare domestic flight economy class round trip", "Travel"),
    ("Business trip hotel accommodation 3 room nights", "Travel"),
    ("Corporate travel log airline code airport code fare", "Travel"),
    ("Car rental petrol site visit miles business travel", "Travel"),
    ("Uber cab airport transfer business trip reimbursement", "Travel"),

    # Category 7: Employee Commuting
    ("employee_id home_zip office_location commute_mode distance_km working_days", "Commute"),
    ("commute_survey transport_mode car_petrol car_diesel bus metro bike", "Commute"),
    ("daily office commute by Metro 18 km per day 22 working days", "Commute"),
    ("employee commuting personal car petrol diesel one_way_distance", "Commute"),
    ("work_from_home wfh_days days_in_office transit_pass bicycle", "Commute"),
    ("staff travel to work carpool 3 days per week 10 km one way", "Commute"),
    ("bus pass subway train daily commute to headquarters", "Commute"),
    ("electric scooter e-bike walk cycle employee commute survey", "Commute"),
    ("monthly commuting log employee name home to office km", "Commute"),
    ("shuttle bus company transport employee pickup drop", "Commute"),
    ("Commute Personal Car Diesel 12 km daily", "Commute"),
    ("two wheeler motorcycle scooter daily office commute", "Commute"),

    # Category 5: Waste Generated in Operations
    ("waste_id waste_type disposal_method weight_kg landfill recycling compost", "Waste"),
    ("facility_name stream_type landfill_mixed recycling_paper compost_food incineration", "Waste"),
    ("Office canteen wet waste sent to compost 45.5 kg", "Waste"),
    ("Landfill mixed office trash 120 kg weekly pickup", "Waste"),
    ("Paper and cardboard recycling 30 kg facility ops", "Waste"),
    ("e-waste hazardous waste plastic disposal tonnes vendor", "Waste"),
    ("municipal solid waste dumpster bin weight kg", "Waste"),
    ("organic food waste anaerobic digestion composting", "Waste"),
    ("scrap metal glass recycling diversion rate waste_stream", "Waste"),
    ("incineration medical waste biomedical disposal facility", "Waste"),
    ("waste hauler manifest weight tons landfill diversion", "Waste"),
    ("packaging waste cardboard shrink wrap recycling", "Waste"),
]


def train_and_save(model_path: str = None):
    if model_path is None:
        model_path = os.path.join(os.path.dirname(__file__), "scope3_classifier.joblib")

    texts = [t for t, _ in TRAINING_DATA]
    labels = [y for _, y in TRAINING_DATA]

    pipeline = Pipeline([
        ("tfidf", TfidfVectorizer(ngram_range=(1, 2), lowercase=True, stop_words="english")),
        ("clf", LogisticRegression(max_iter=1000, C=2.0)),
    ])
    pipeline.fit(texts, labels)
    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    joblib.dump(pipeline, model_path)
    print(f"Trained & saved Scope 3 ML classifier to {model_path}")
    return pipeline


if __name__ == "__main__":
    train_and_save()
