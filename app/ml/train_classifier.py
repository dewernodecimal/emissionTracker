import os
import re
import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score
from sklearn.pipeline import FeatureUnion, Pipeline


def normalize_text(text: str) -> str:
    """Normalize column names and row values (splits snake_case, punctuation, and casing)."""
    if not isinstance(text, str):
        text = str(text)
    text = re.sub(r"[_\-/().,:;|\[\]{}]+", " ", text.lower())
    text = re.sub(r"\s+", " ", text).strip()
    return text


# Comprehensive 4-class Scope 3 training corpus: Travel (Cat 6), Commute (Cat 7), Waste (Cat 5), Unknown
TRAINING_DATA = [
    # ── Category 6: Business Travel ──
    ("flight number origin destination airline ticket cost cabin class business travel", "Travel"),
    ("booking id departure city arrival city flight distance km passenger km", "Travel"),
    ("emp id travel date mode of travel distance km origin destination city no of nights dept cost inr", "Travel"),
    ("hotel name check in check out room nights hotel stay city business trip", "Travel"),
    ("rail ticket train number station departure arrival pnr business travel", "Travel"),
    ("rental car vehicle type pickup location dropoff location travel expense", "Travel"),
    ("flight mumbai to delhi indigo 1150 km client pitch 2 nights hotel", "Travel"),
    ("train bengaluru to chennai 350 km client visit", "Travel"),
    ("airfare domestic flight economy class round trip", "Travel"),
    ("international flight business class london heathrow lhr to mumbai bom", "Travel"),
    ("business trip hotel accommodation 3 room nights marriott taj hilton", "Travel"),
    ("corporate travel log airline code airport code fare", "Travel"),
    ("car rental petrol site visit miles business travel", "Travel"),
    ("airport taxi uber cab transfer business trip reimbursement", "Travel"),
    ("employee id travel date mode hotel train flight distance km cost inr", "Travel"),
    ("flight bom to del air india vistara economy passenger km", "Travel"),
    ("flight blr to hyd spicejet akasa domestic air travel", "Travel"),
    ("flight maa to sin singapore airlines long haul flight", "Travel"),
    ("flight del to dxb emirates international business trip", "Travel"),
    ("flight jfk to sfo united delta american airlines air travel", "Travel"),
    ("high speed rail eurostar shinkansen vande bharat intercity train ticket", "Travel"),
    ("sleeper train ac chair car irctc rail journey client onsite", "Travel"),
    ("hotel booking 4 nights single occupancy conference accommodation", "Travel"),
    ("lodging expense hotel room nights check in check out guest city", "Travel"),
    ("avis hertz zoomcar rental sedan airport pickup business travel", "Travel"),
    ("travel voucher trip id purpose client meeting conference seminar", "Travel"),
    ("mode flight distance 7200 km ravi k employee travel log", "Travel"),
    ("flight -500 km car 0 km employee mode distance unit date", "Travel"),
    ("travel agency invoice air ticket pnr sector bom lhr fare", "Travel"),
    ("outbound flight return flight layover baggage boarding pass", "Travel"),
    ("business travel emission log short haul medium haul long haul flight", "Travel"),
    ("charter bus intercity coach greyhound business excursion", "Travel"),
    ("ferry water taxi port departure arrival business travel", "Travel"),
    ("per diem hotel stay nights flight distance origin destination", "Travel"),
    ("sales trip client visit airfare hotel taxi reimbursement", "Travel"),
    ("executive travel itinerary departure airport arrival airport", "Travel"),
    ("conference travel flight booking hotel reservation nights", "Travel"),
    ("domestic air travel passenger miles economy premium economy", "Travel"),
    ("long haul international airfare first class business class", "Travel"),
    ("train journey intercity express passenger km ticket cost", "Travel"),
    ("hotel nights stayed room type city country travel expense", "Travel"),
    ("hired car rental vehicle mileage fuel type business trip", "Travel"),
    ("trip start date trip end date destination country flight hotel", "Travel"),
    ("airline carrier flight miles origin airport destination airport", "Travel"),
    ("corporate card travel spend air hotel rail rental car", "Travel"),

    # ── Category 7: Employee Commuting ──
    ("employee id home zip office location commute mode distance km working days", "Commute"),
    ("employee id vehicle type one way km unit days per week department wfh days", "Commute"),
    ("commute survey transport mode car petrol car diesel bus metro bike", "Commute"),
    ("daily office commute by metro 18 km per day 22 working days", "Commute"),
    ("employee commuting personal car petrol diesel one way distance", "Commute"),
    ("work from home wfh days days in office transit pass bicycle", "Commute"),
    ("staff travel to work carpool 3 days per week 10 km one way", "Commute"),
    ("bus pass subway train daily commute to headquarters", "Commute"),
    ("electric scooter e bike walk cycle employee commute survey", "Commute"),
    ("monthly commuting log employee name home to office km", "Commute"),
    ("shuttle bus company transport employee pickup drop", "Commute"),
    ("commute personal car diesel 12 km daily", "Commute"),
    ("two wheeler motorcycle scooter daily office commute", "Commute"),
    ("commute work from home 0 km engineering wfh", "Commute"),
    ("vehicle type diesel ev petrol cng one way km days per week wfh days", "Commute"),
    ("annual employee commute questionnaire mode of transport round trip km", "Commute"),
    ("office attendance days remote work days hybrid schedule commute distance", "Commute"),
    ("public transport metro rail local train daily office travel", "Commute"),
    ("carpooling shared ride 3 passengers home to workplace km", "Commute"),
    ("electric vehicle ev car daily commute charging home to office", "Commute"),
    ("bicycle walking zero emission commute days per week", "Commute"),
    ("cng auto rickshaw bus metro last mile office commute", "Commute"),
    ("staff commuting footprint one way miles working days per month", "Commute"),
    ("home postcode office site primary commute mode secondary mode", "Commute"),
    ("hybrid car hatchback suv petrol daily work commute distance", "Commute"),
    ("company bus shuttle route employee boarding stop office drop", "Commute"),
    ("remote worker telecommuting wfh electricity home office days", "Commute"),
    ("commuter survey respondent dept mode bus car metro two wheeler", "Commute"),
    ("average daily commute km days commuted per week wfh", "Commute"),
    ("motorbike moped petrol scooter 15 km one way 5 days per week", "Commute"),
    ("suburban railway local train pass monthly season ticket commute", "Commute"),
    ("employee transit survey home to work distance travel time", "Commute"),
    ("vanpool ride hail uber pool daily commute to tech park", "Commute"),
    ("workdays per year wfh percentage commute vehicle fuel type", "Commute"),
    ("personal vehicle diesel sedan 20 km one way 4 days week", "Commute"),
    ("metro line subway station daily rider employee commuting", "Commute"),
    ("city bus bmtc best dtc public bus commute to office", "Commute"),
    ("walk e scooter bike lane active commuting survey", "Commute"),
    ("employee commute log vehicle category one way distance wfh", "Commute"),
    ("staff daily travel home address office campus km per day", "Commute"),
    ("telework days onsite days commuting mode fuel petrol diesel ev", "Commute"),
    ("car share colleague ride office commute round trip distance", "Commute"),
    ("commute distance miles days in office per week transport type", "Commute"),
    ("employee survey how do you travel to work car bus train bike", "Commute"),
    ("office commuter log one way km round trip km working days", "Commute"),

    # ── Category 5: Waste Generated in Operations ──
    ("waste id waste type disposal method weight kg landfill recycling compost", "Waste"),
    ("date waste type qty unit disposal method vendor location", "Waste"),
    ("facility name stream type landfill mixed recycling paper compost food incineration", "Waste"),
    ("office canteen wet waste sent to compost 45.5 kg", "Waste"),
    ("cafeteria food leftovers 12.5 kg admin compost", "Waste"),
    ("landfill mixed office trash 120 kg weekly pickup", "Waste"),
    ("paper and cardboard recycling 30 kg facility ops", "Waste"),
    ("msw plastics glass e waste metric ton recycled municipalcorp", "Waste"),
    ("e waste hazardous waste plastic disposal tonnes vendor", "Waste"),
    ("municipal solid waste dumpster bin weight kg", "Waste"),
    ("organic food waste anaerobic digestion composting", "Waste"),
    ("scrap metal glass recycling diversion rate waste stream", "Waste"),
    ("incineration medical waste biomedical disposal facility", "Waste"),
    ("waste hauler manifest weight tons landfill diversion", "Waste"),
    ("packaging waste cardboard shrink wrap recycling", "Waste"),
    ("hazardous chemical waste drum disposal authorized recycler", "Waste"),
    ("wet waste dry waste segregated trash facility housekeeping", "Waste"),
    ("wood pallets corrugated boxes baled cardboard recycled kg", "Waste"),
    ("electronic waste monitors laptops batteries e waste recycler", "Waste"),
    ("wastewater effluent treatment plant sludge disposal kg", "Waste"),
    ("construction demolition debris concrete rubble landfill tonnes", "Waste"),
    ("plastic pet hdpe ldpe film recycled waste vendor", "Waste"),
    ("canteen organic waste vermicompost biobin kg per day", "Waste"),
    ("incinerated waste energy recovery waste to energy plant", "Waste"),
    ("general office refuse black bag landfill hauler pickup", "Waste"),
    ("confidential paper shredding pulping recycling certificate", "Waste"),
    ("aluminum cans tin steel scrap metal recycled weight", "Waste"),
    ("glass bottles cullet recycling weight kg facility waste", "Waste"),
    ("used printer toner cartridges e waste takeback recycling", "Waste"),
    ("industrial sludge filter cake co processing cement kiln", "Waste"),
    ("garden trimmings yard green waste mulching composting", "Waste"),
    ("waste audit report landfill vs recycled vs composted tonnes", "Waste"),
    ("solid waste generation log waste category disposal route qty", "Waste"),
    ("trash bin collection weight metric tons municipal landfill", "Waste"),
    ("food scrap kitchen waste biogas anaerobic digester kg", "Waste"),
    ("mixed recyclables commingled dry waste material recovery facility", "Waste"),
    ("non hazardous operational waste landfill disposal manifest", "Waste"),
    ("factory scrap offcuts metal shavings sent for recycling", "Waste"),
    ("warehouse packaging foam stretch film plastic waste kg", "Waste"),
    ("sanitary waste incineration autoclaving authorized vendor", "Waste"),
    ("monthly waste register waste stream quantity unit disposal contractor", "Waste"),
    ("zero waste to landfill tracker composted recycled incinerated", "Waste"),
    ("msw municipal solid waste grams kg metric ton landfill recycled", "Waste"),
    ("discarded furniture office fixtures bulky waste disposal", "Waste"),
    ("battery waste lead acid lithium ion authorized e waste disposal", "Waste"),

    # ── Out-of-Scope / Non-Emission Datasets (Unknown) ──
    ("invoice no client name product price usd paid", "Unknown"),
    ("inv0 xyz ltd widget b 3079.89 yes widget a abc corp", "Unknown"),
    ("order id customer name sku quantity unit price total revenue", "Unknown"),
    ("payroll id employee name basic salary hra tax deduction net pay", "Unknown"),
    ("account code ledger description debit credit balance fiscal year", "Unknown"),
    ("ticket id severity bug summary assigned engineer sprint status", "Unknown"),
    ("campaign name impressions clicks ctr cpc conversions ad spend", "Unknown"),
    ("server ip cpu usage ram percent disk iops latency ms http status", "Unknown"),
    ("student id course code midterm score final grade gpa", "Unknown"),
    ("product id product name category stock on hand reorder level warehouse", "Unknown"),
    ("lead id company contact email phone deal stage expected close", "Unknown"),
    ("patient id age blood pressure heart rate diagnosis prescription", "Unknown"),
    ("transaction id timestamp sender account receiver account amount status", "Unknown"),
    ("vendor invoice po number payment terms gst tax total payable", "Unknown"),
    ("employee roster join date job title manager performance rating", "Unknown"),
    ("website url pageviews bounce rate session duration organic traffic", "Unknown"),
    ("asset tag laptop serial number mac address assigned user warranty", "Unknown"),
    ("bank statement value date cheque ref withdrawal deposit closing balance", "Unknown"),
    ("subscription id plan tier mrr churn status renewal date", "Unknown"),
    ("sensor id temperature celsius humidity pressure hpa reading", "Unknown"),
    ("applicant id resume source interview round offer status hiring manager", "Unknown"),
    ("project id milestone deliverable owner due date completion percent", "Unknown"),
    ("ticker open high low close volume market cap pe ratio", "Unknown"),
    ("survey id nps score customer feedback satisfaction rating", "Unknown"),
    ("book isbn title author publisher publication year copies", "Unknown"),
    ("contract id counterparty start date expiry date legal status", "Unknown"),
    ("username login time ip address user agent session id", "Unknown"),
    ("store id pos terminal receipt number item barcode discount tax", "Unknown"),
    ("leave id employee leave type start date end date approved by", "Unknown"),
    ("training module completion date quiz score certificate status", "Unknown"),
]


def train_and_save(model_path: str = None):
    if model_path is None:
        model_path = os.path.join(os.path.dirname(__file__), "scope3_classifier.joblib")

    texts = [normalize_text(t) for t, _ in TRAINING_DATA]
    labels = [y for _, y in TRAINING_DATA]

    features = FeatureUnion([
        (
            "word_tfidf",
            TfidfVectorizer(
                ngram_range=(1, 2),
                lowercase=True,
                stop_words="english",
                sublinear_tf=True,
            ),
        ),
        (
            "char_tfidf",
            TfidfVectorizer(
                analyzer="char_wb",
                ngram_range=(3, 5),
                lowercase=True,
                sublinear_tf=True,
            ),
        ),
    ])

    pipeline = Pipeline([
        ("features", features),
        ("clf", LogisticRegression(C=14.0, max_iter=2000, class_weight="balanced")),
    ])

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    scores = cross_val_score(pipeline, texts, labels, cv=cv, scoring="accuracy")
    print(f"5-Fold Cross-Validation Accuracy: {scores.mean():.2%} (+/- {scores.std():.2%})")

    pipeline.fit(texts, labels)
    os.makedirs(os.path.dirname(model_path), exist_ok=True)
    joblib.dump(pipeline, model_path)
    print(f"Trained & saved Scope 3 ML classifier to {model_path}")
    return pipeline


if __name__ == "__main__":
    train_and_save()
