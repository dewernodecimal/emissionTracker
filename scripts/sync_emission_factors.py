"""Extract official Scope 3 emission factors from EPA Hub 2025, UK DEFRA 2024 v1.1,
and EPA WARM v15.2 workbooks and synchronize the PostgreSQL master emission_factors table.

Preserves existing factor_ids (so foreign keys in calculated_emissions remain intact)
and records every value update in factor_change_logs for full ESG auditability.
"""
import os
import sys
import tempfile
from decimal import Decimal

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from app.database import get_connection
from app.services.db_service import ensure_factor_logs_table

MILE_TO_KM = 1.609344
SHORT_TON_TO_KG = 907.18474  # 2,000 lbs in kg; 1 MTCO2e/short_ton = 1000 / 907.18474 kg CO2e/kg

DEFAULT_WARM_XLS = r"C:\Users\vedug\Downloads\warm_v15.2.xls"
DEFAULT_DEFRA_XLSX = r"C:\Users\vedug\Downloads\ghg-conversion-factors-2024-condensed_set__for_most_users__v1_1.xlsx"
DEFAULT_EPA_HUB_XLSX = r"C:\Users\vedug\Downloads\ghg-emission-factors-hub-2025.xlsx"


def _load_warm_workbook(xls_path: str) -> dict[str, pd.DataFrame]:
    """Open EPA WARM v15.2 (.xls with default BIFF8 protection) via Excel COM into pandas."""
    try:
        xl = pd.ExcelFile(xls_path)
        return {
            "Summary Data": xl.parse("Summary Data"),
            "Landfilling EFs": xl.parse("Landfilling EFs", header=None),
            "Avoided Utility": xl.parse("Avoided Utility", header=None),
        }
    except Exception:
        import subprocess

        tmp_xlsx = os.path.join(tempfile.gettempdir(), "warm_v15_2_unlocked.xlsx")
        if not os.path.exists(tmp_xlsx):
            ps_script = (
                f"$excel = New-Object -ComObject Excel.Application; "
                f"$excel.Visible = $false; $excel.DisplayAlerts = $false; "
                f"try {{ $wb = $excel.Workbooks.Open('{xls_path}', 0, $true); "
                f"$wb.SaveAs('{tmp_xlsx}', 51); $wb.Close($false) }} "
                f"finally {{ $excel.Quit() }}"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True)
        xl = pd.ExcelFile(tmp_xlsx)
        return {
            "Summary Data": xl.parse("Summary Data"),
            "Landfilling EFs": xl.parse("Landfilling EFs", header=None),
            "Avoided Utility": xl.parse("Avoided Utility", header=None),
        }


def extract_all_factors(
    epa_path: str = DEFAULT_EPA_HUB_XLSX,
    defra_path: str = DEFAULT_DEFRA_XLSX,
    warm_path: str = DEFAULT_WARM_XLS,
) -> list[dict]:
    """Programmatically extract and unit-normalize Scope 3 Cat 5, 6, 7 factors from all 3 workbooks."""
    # ── 1. EPA GHG Emission Factors Hub (2025) ──
    epa_df = pd.read_excel(epa_path, sheet_name="Emission Factors Hub", header=None)

    # Read 100-year AR5 GWPs directly from Table 11
    gwp_map = {}
    for r in range(522, 530):
        formula = str(epa_df.iloc[r, 3]).strip()
        if formula in {"CO2", "CH4", "N2O"}:
            gwp_map[formula] = float(epa_df.iloc[r, 4])
    assert gwp_map == {"CO2": 1.0, "CH4": 28.0, "N2O": 265.0}, f"Unexpected GWPs: {gwp_map}"

    # Parse Table 10 (Scope 3 Cat 6 & 7) -> kg CO2e per km / passenger-km
    epa_t10 = {}
    for r in range(503, 515):
        vtype = str(epa_df.iloc[r, 2]).strip()
        co2_kg = float(epa_df.iloc[r, 3])
        ch4_g = float(epa_df.iloc[r, 4])
        n2o_g = float(epa_df.iloc[r, 5])
        co2e_per_mile = (
            co2_kg * gwp_map["CO2"]
            + (ch4_g / 1000.0) * gwp_map["CH4"]
            + (n2o_g / 1000.0) * gwp_map["N2O"]
        )
        epa_t10[vtype] = round(co2e_per_mile / MILE_TO_KM, 6)

    # Parse Table 9 (Scope 3 Cat 5 Waste) -> kg CO2e per kg (from MTCO2e / short ton)
    # Columns: 2=Material, 3=Recycled, 4=Landfilled, 5=Combusted, 6=Composted, 7=AD_Dry, 8=AD_Wet
    epa_t9 = {}
    t9_cols = {3: "recycled", 4: "landfilled", 5: "combusted", 6: "composted", 7: "ad_dry", 8: "ad_wet"}
    for r in range(435, 496):
        mat = str(epa_df.iloc[r, 2]).strip()
        if not mat or mat == "nan":
            continue
        epa_t9[mat] = {}
        for col_idx, method_key in t9_cols.items():
            val = epa_df.iloc[r, col_idx]
            if pd.notna(val) and str(val).strip() != "":
                mt_per_st = float(val)
                epa_t9[mat][method_key] = {
                    "raw": mt_per_st,
                    "kg_per_kg": round(mt_per_st * 1000.0 / SHORT_TON_TO_KG, 6),
                }

    # ── 2. UK DEFRA Conversion Factors 2024 (Condensed Set v1.1) ──
    defra_xl = pd.ExcelFile(defra_path)
    df_air = defra_xl.parse("Business travel- air", header=None)
    df_land = defra_xl.parse("Business travel- land", header=None)
    df_pv = defra_xl.parse("Passenger vehicles", header=None)
    df_ev = defra_xl.parse("UK electricity for EVs", header=None)
    df_ev_td = defra_xl.parse("UK electricity T&D for EVs", header=None)
    df_hotel = defra_xl.parse("Hotel stay", header=None)
    df_waste = defra_xl.parse("Waste disposal", header=None)
    df_wfh = defra_xl.parse("Homeworking", header=None)

    def _find_row(df: pd.DataFrame, col_checks: dict[int, str]) -> pd.Series:
        for i in range(len(df)):
            ok = True
            for c_idx, expected in col_checks.items():
                cell = str(df.iloc[i, c_idx]).strip().lower() if pd.notna(df.iloc[i, c_idx]) else ""
                if cell != expected.lower():
                    ok = False
                    break
            if ok:
                return df.iloc[i]
        raise KeyError(f"Could not find row matching {col_checks}")

    # DEFRA Cars (Average car, km) from Passenger vehicles
    pv_avg_km = _find_row(df_pv, {1: "Average car", 2: "km"})
    ev_avg_km = _find_row(df_ev, {1: "Average car", 2: "km"})
    ev_td_avg_km = _find_row(df_ev_td, {1: "Average car", 2: "km"})
    motorbike_avg_km = _find_row(df_pv, {1: "Average", 2: "km"})

    defra_car_diesel = round(float(pv_avg_km[3]), 6)
    defra_car_petrol = round(float(pv_avg_km[7]), 6)
    defra_car_hybrid = round(float(pv_avg_km[11]), 6)
    defra_car_cng = round(float(pv_avg_km[15]), 6)
    defra_car_lpg = round(float(pv_avg_km[19]), 6)
    defra_car_unknown = round(float(pv_avg_km[23]), 6)
    defra_car_phev = round(float(pv_avg_km[27]) + float(ev_avg_km[3]) + float(ev_td_avg_km[3]), 6)
    defra_car_bev = round(float(ev_avg_km[7]) + float(ev_td_avg_km[7]), 6)
    defra_motorbike_avg = round(float(motorbike_avg_km[3]), 6)

    # DEFRA Land travel
    taxi_km_idx = None
    for i in range(len(df_land)):
        if str(df_land.iloc[i, 1]).strip() == "Regular taxi":
            # Next row is unit 'km'
            if str(df_land.iloc[i + 1, 2]).strip() == "km":
                taxi_km_idx = i + 1
                break
    defra_taxi_km = round(float(df_land.iloc[taxi_km_idx, 3]), 6)
    defra_bus_avg = round(float(_find_row(df_land, {1: "Average local bus", 2: "passenger.km"})[3]), 6)
    defra_coach = round(float(_find_row(df_land, {1: "Coach", 2: "passenger.km"})[3]), 6)
    defra_nat_rail = round(float(_find_row(df_land, {1: "National rail", 2: "passenger.km"})[3]), 6)
    defra_intl_rail = round(float(_find_row(df_land, {1: "International rail", 2: "passenger.km"})[3]), 6)
    defra_tram = round(float(_find_row(df_land, {1: "Light rail and tram", 2: "passenger.km"})[3]), 6)
    defra_underground = round(float(_find_row(df_land, {1: "London Underground", 2: "passenger.km"})[3]), 6)

    # DEFRA Air travel (With RF, col 4)
    # Forward-fill Haul column (col 1) in air block rows 22..35
    air_records = {}
    cur_haul = ""
    for i in range(22, 36):
        if pd.notna(df_air.iloc[i, 1]) and str(df_air.iloc[i, 1]).strip():
            cur_haul = str(df_air.iloc[i, 1]).strip()
        cls = str(df_air.iloc[i, 2]).strip()
        val_rf = round(float(df_air.iloc[i, 4]), 6)
        air_records[(cur_haul, cls)] = val_rf

    # DEFRA Hotel stay (Room per night)
    hotel_by_country = {}
    for i in range(21, 80):
        c_name = str(df_hotel.iloc[i, 1]).strip() if pd.notna(df_hotel.iloc[i, 1]) else ""
        val = df_hotel.iloc[i, 3]
        if c_name and c_name != "Country" and pd.notna(val):
            hotel_by_country[c_name] = round(float(val), 6)
    defra_hotel_global_mean = round(sum(hotel_by_country.values()) / len(hotel_by_country), 6)

    # DEFRA Waste disposal (tonnes -> kg CO2e / kg)
    comm_waste_row = _find_row(df_waste, {1: "Commercial and industrial waste", 2: "tonnes"})
    defra_comm_landfill = round(float(comm_waste_row[8]) / 1000.0, 6)

    # DEFRA Homeworking
    wfh_row = _find_row(df_wfh, {0: "Homeworking (office equipment + heating)"})
    defra_homeworking_hr = round(float(wfh_row[2]), 6)

    # ── 3. EPA WARM v15.2 (2020) ──
    warm_sheets = _load_warm_workbook(warm_path)
    warm_sum = warm_sheets["Summary Data"]
    warm_lf = warm_sheets["Landfilling EFs"]

    def _warm_lf_row(mat_name: str) -> pd.Series:
        for i in range(14, len(warm_lf)):
            cell = str(warm_lf.iloc[i, 1]).strip().lower() if pd.notna(warm_lf.iloc[i, 1]) else ""
            if cell == mat_name.lower():
                return warm_lf.iloc[i]
        raise KeyError(f"WARM Landfilling EFs material not found: {mat_name}")

    def _warm_sum_row(mat_name: str) -> pd.Series:
        for i in range(len(warm_sum)):
            cell = str(warm_sum.iloc[i, 0]).strip().lower() if pd.notna(warm_sum.iloc[i, 0]) else ""
            if cell == mat_name.lower():
                return warm_sum.iloc[i]
        raise KeyError(f"WARM Summary Data material not found: {mat_name}")

    lf_msw = _warm_lf_row("Mixed MSW")
    # Gross CH4 generation (cols 2=No recovery, 3=Flaring, 4=Energy recovery) + Transport to LF (col 7)
    warm_msw_no_rec = round((float(lf_msw[2]) + float(lf_msw[7])) * 1000.0 / SHORT_TON_TO_KG, 6)
    warm_msw_flare = round((float(lf_msw[3]) + float(lf_msw[7])) * 1000.0 / SHORT_TON_TO_KG, 6)
    warm_msw_lfgte = round((float(lf_msw[4]) + float(lf_msw[7])) * 1000.0 / SHORT_TON_TO_KG, 6)

    lf_inert = _warm_lf_row("Aluminum Cans")
    warm_inert_lf = round(float(lf_inert[8]) * 1000.0 / SHORT_TON_TO_KG, 6)

    lf_lumber = _warm_lf_row("Dimensional Lumber")
    warm_wood_lf = round((float(lf_lumber[5]) + float(lf_lumber[7])) * 1000.0 / SHORT_TON_TO_KG, 6)

    sum_msw = _warm_sum_row("Mixed MSW")
    # Gross combustion = Net combustion (col 8) - Avoided Utility offset (col 15, negative)
    warm_msw_comb_gross = round((float(sum_msw.iloc[8]) - float(sum_msw.iloc[15])) * 1000.0 / SHORT_TON_TO_KG, 6)

    SRC_EPA = "EPA GHG Emission Factors Hub"
    SRC_DEFRA = "UK DEFRA Conversion Factors"
    SRC_WARM = "EPA WARM v15.2"

    # Master catalog: (source_name, scope_category, category_name, activity_type, unit, co2e_factor, provenance)
    factors = [
        # ── Existing 19 Core Factors (updated in-place from the 3 official workbooks) ──
        (SRC_EPA, 6, "Travel", "flight_short", "passenger-km",
         epa_t10["Air Travel - Short Haul (< 300 miles)"],
         "EPA Hub 2025 Table 10 'Air Travel - Short Haul (<300 mi)': 0.208928 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_EPA, 6, "Travel", "flight_medium", "passenger-km",
         epa_t10["Air Travel - Medium Haul (>= 300 miles, < 2300 miles)"],
         "EPA Hub 2025 Table 10 'Air Travel - Medium Haul (300-2300 mi)': 0.130103 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_EPA, 6, "Travel", "flight_long", "passenger-km",
         epa_t10["Air Travel - Long Haul (>= 2300 miles)"],
         "EPA Hub 2025 Table 10 'Air Travel - Long Haul (>=2300 mi)': 0.164395 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_EPA, 6, "Travel", "rail", "passenger-km",
         epa_t10["Intercity Rail - National Average C"],
         "EPA Hub 2025 Table 10 'Intercity Rail - National Average': 0.096754 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_EPA, 6, "Travel", "rental_car", "km",
         epa_t10["Passenger Car A"],
         "EPA Hub 2025 Table 10 'Passenger Car': 0.298570 kg CO2e/vehicle-mile / 1.609344 km/mi"),
        (SRC_DEFRA, 6, "Travel", "hotel_stay", "room-night",
         defra_hotel_global_mean,
         f"UK DEFRA 2024 v1.1 'Hotel stay' global 39-country mean ({len(hotel_by_country)} countries): {defra_hotel_global_mean:.6f} kg CO2e/room-night"),

        (SRC_DEFRA, 7, "Commute", "car_petrol", "km",
         defra_car_petrol,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - Petrol: 0.164500 kg CO2e/km"),
        (SRC_DEFRA, 7, "Commute", "car_diesel", "km",
         defra_car_diesel,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - Diesel: 0.169840 kg CO2e/km"),
        (SRC_DEFRA, 7, "Commute", "car_ev", "km",
         defra_car_bev,
         "UK DEFRA 2024 v1.1 'UK electricity for EVs' + 'T&D for EVs' Average Battery EV (0.04358 + 0.00386): 0.047440 kg CO2e/km"),
        (SRC_DEFRA, 7, "Commute", "two_wheeler", "km",
         defra_motorbike_avg,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Motorbike - Average: 0.113670 kg CO2e/km"),
        (SRC_EPA, 7, "Commute", "auto_rickshaw", "km",
         0.065000,
         "Retained India 3-wheeler auto-rickshaw benchmark (not listed in US EPA / UK DEFRA workbooks)"),
        (SRC_EPA, 7, "Commute", "bus", "passenger-km",
         epa_t10["Bus"],
         "EPA Hub 2025 Table 10 'Bus': 0.066632 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_DEFRA, 7, "Commute", "metro", "passenger-km",
         defra_underground,
         "UK DEFRA 2024 v1.1 'Business travel- land' London Underground / Metro: 0.027800 kg CO2e/passenger-km"),
        (SRC_DEFRA, 7, "Commute", "bike", "km",
         0.000000,
         "Zero direct operational emissions for active cycling / walking"),

        (SRC_EPA, 5, "Waste", "landfill_mixed", "kg",
         epa_t9["Mixed MSW"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed MSW - Landfilled': 0.58 MTCO2e/short ton * 1000 / 907.18474 kg"),
        (SRC_EPA, 5, "Waste", "recycling_paper", "kg",
         epa_t9["Office Paper"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Office Paper - Recycled': 0.02 MTCO2e/short ton * 1000 / 907.18474 kg"),
        (SRC_EPA, 5, "Waste", "recycling_mixed", "kg",
         epa_t9["Mixed Recyclables"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Recyclables - Recycled': 0.09 MTCO2e/short ton * 1000 / 907.18474 kg"),
        (SRC_EPA, 5, "Waste", "compost_food", "kg",
         epa_t9["Food Waste"]["composted"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Food Waste - Composted': 0.11 MTCO2e/short ton * 1000 / 907.18474 kg"),
        (SRC_EPA, 5, "Waste", "incineration", "kg",
         epa_t9["Mixed MSW"]["combusted"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed MSW - Combusted': 0.43 MTCO2e/short ton * 1000 / 907.18474 kg"),

        # ── Expanded Granular Factors Extracted from EPA Hub 2025, UK DEFRA 2024 & EPA WARM v15.2 ──
        # Category 5: Material-specific EPA Hub 2025 Table 9 factors
        (SRC_EPA, 5, "Waste", "recycling_cardboard", "kg",
         epa_t9["Corrugated Containers"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Corrugated Containers - Recycled': 0.11 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "recycling_plastics", "kg",
         epa_t9["Mixed Plastics"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Plastics - Recycled': 0.22 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "recycling_metals", "kg",
         epa_t9["Mixed Metals"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Metals - Recycled': 0.23 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "recycling_glass", "kg",
         epa_t9["Glass"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Glass - Recycled': 0.05 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "recycling_ewaste", "kg",
         epa_t9["Mixed Electronics"]["recycled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Electronics - Recycled': 0.02 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_paper", "kg",
         epa_t9["Mixed Paper (general)"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Paper (general) - Landfilled': 0.89 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_food", "kg",
         epa_t9["Food Waste"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Food Waste - Landfilled': 0.68 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_yard", "kg",
         epa_t9["Yard Trimmings"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Yard Trimmings - Landfilled': 0.36 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_plastics", "kg",
         epa_t9["Mixed Plastics"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Plastics - Landfilled': 0.02 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_ewaste", "kg",
         epa_t9["Mixed Electronics"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Electronics - Landfilled': 0.02 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "landfill_construction", "kg",
         epa_t9["Concrete"]["landfilled"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Concrete/Bricks/Drywall - Landfilled': 0.02 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "compost_yard", "kg",
         epa_t9["Yard Trimmings"]["composted"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Yard Trimmings - Composted': 0.14 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "compost_mixed_organics", "kg",
         epa_t9["Mixed Organics"]["composted"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Organics - Composted': 0.13 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "anaerobic_digestion_food", "kg",
         epa_t9["Food Waste (non-meat)"]["ad_wet"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Food Waste - Anaerobically Digested (Wet)': 0.11 MTCO2e/short ton"),
        (SRC_EPA, 5, "Waste", "incineration_plastics", "kg",
         epa_t9["Mixed Plastics"]["combusted"]["kg_per_kg"],
         "EPA Hub 2025 Table 9 'Mixed Plastics - Combusted': 2.34 MTCO2e/short ton"),

        # Category 5: EPA WARM v15.2 Landfilling & Gross Combustion pathways + UK DEFRA Commercial Landfill
        (SRC_WARM, 5, "Waste", "warm_landfill_msw_no_recovery", "kg",
         warm_msw_no_rec,
         "EPA WARM v15.2 'Landfilling EFs' Mixed MSW without LFG recovery (gross CH4 + transport)"),
        (SRC_WARM, 5, "Waste", "warm_landfill_msw_flaring", "kg",
         warm_msw_flare,
         "EPA WARM v15.2 'Landfilling EFs' Mixed MSW with LFG flaring (gross CH4 + transport)"),
        (SRC_WARM, 5, "Waste", "warm_landfill_msw_energy_recovery", "kg",
         warm_msw_lfgte,
         "EPA WARM v15.2 'Landfilling EFs' Mixed MSW with LFG energy recovery (gross CH4 + transport)"),
        (SRC_WARM, 5, "Waste", "warm_landfill_inert", "kg",
         warm_inert_lf,
         "EPA WARM v15.2 'Landfilling EFs' Inert/Metals/Plastics/Electronics landfilling transport & equipment"),
        (SRC_WARM, 5, "Waste", "warm_landfill_wood", "kg",
         warm_wood_lf,
         "EPA WARM v15.2 'Landfilling EFs' Dimensional Lumber national avg gross CH4 + transport"),
        (SRC_WARM, 5, "Waste", "warm_combustion_msw_gross", "kg",
         warm_msw_comb_gross,
         "EPA WARM v15.2 'Summary Data' Mixed MSW gross combustion (excluding avoided utility credit)"),
        (SRC_DEFRA, 5, "Waste", "defra_landfill_commercial", "kg",
         defra_comm_landfill,
         "UK DEFRA 2024 v1.1 'Waste disposal' Commercial & industrial waste - Landfill (520.3342 kg/tonne)"),

        # Category 6: Granular Business Travel factors (UK DEFRA 2024 & EPA Hub 2025)
        (SRC_DEFRA, 6, "Travel", "flight_domestic", "passenger-km",
         air_records[("Domestic, to/from UK", "Average passenger")],
         "UK DEFRA 2024 v1.1 'Business travel- air' Domestic average passenger (with RF)"),
        (SRC_DEFRA, 6, "Travel", "flight_short_economy", "passenger-km",
         air_records[("Short-haul, to/from UK", "Economy class")],
         "UK DEFRA 2024 v1.1 'Business travel- air' Short-haul Economy class (with RF)"),
        (SRC_DEFRA, 6, "Travel", "flight_short_business", "passenger-km",
         air_records[("Short-haul, to/from UK", "Business class")],
         "UK DEFRA 2024 v1.1 'Business travel- air' Short-haul Business class (with RF)"),
        (SRC_DEFRA, 6, "Travel", "flight_long_economy", "passenger-km",
         air_records[("Long-haul, to/from UK", "Economy class")],
         "UK DEFRA 2024 v1.1 'Business travel- air' Long-haul Economy class (with RF)"),
        (SRC_DEFRA, 6, "Travel", "flight_long_business", "passenger-km",
         air_records[("Long-haul, to/from UK", "Business class")],
         "UK DEFRA 2024 v1.1 'Business travel- air' Long-haul Business class (with RF)"),
        (SRC_DEFRA, 6, "Travel", "flight_international", "passenger-km",
         air_records[("International, to/from non-UK", "Average passenger")],
         "UK DEFRA 2024 v1.1 'Business travel- air' International non-UK average passenger (with RF)"),
        (SRC_DEFRA, 6, "Travel", "taxi", "km",
         defra_taxi_km,
         "UK DEFRA 2024 v1.1 'Business travel- land' Regular taxi (kg CO2e/km)"),
        (SRC_DEFRA, 6, "Travel", "travel_bus_coach", "passenger-km",
         defra_coach,
         "UK DEFRA 2024 v1.1 'Business travel- land' Coach (kg CO2e/passenger-km)"),
        (SRC_DEFRA, 6, "Travel", "rail_national_uk", "passenger-km",
         defra_nat_rail,
         "UK DEFRA 2024 v1.1 'Business travel- land' National rail (kg CO2e/passenger-km)"),
        (SRC_DEFRA, 6, "Travel", "rail_international", "passenger-km",
         defra_intl_rail,
         "UK DEFRA 2024 v1.1 'Business travel- land' International rail / Eurostar (kg CO2e/passenger-km)"),
        (SRC_EPA, 6, "Travel", "light_duty_truck_suv", "km",
         epa_t10["Light-Duty Truck B"],
         "EPA Hub 2025 Table 10 'Light-Duty Truck / SUV': 0.396637 kg CO2e/vehicle-mile / 1.609344 km/mi"),
        (SRC_DEFRA, 6, "Travel", "hotel_stay_uk", "room-night",
         hotel_by_country["UK"],
         "UK DEFRA 2024 v1.1 'Hotel stay' United Kingdom: 10.400000 kg CO2e/room-night"),
        (SRC_DEFRA, 6, "Travel", "hotel_stay_us", "room-night",
         hotel_by_country["United States"],
         "UK DEFRA 2024 v1.1 'Hotel stay' United States: 16.100000 kg CO2e/room-night"),
        (SRC_DEFRA, 6, "Travel", "hotel_stay_india", "room-night",
         hotel_by_country["India"],
         "UK DEFRA 2024 v1.1 'Hotel stay' India: 58.900000 kg CO2e/room-night"),
        (SRC_DEFRA, 6, "Travel", "hotel_stay_singapore", "room-night",
         hotel_by_country["Singapore"],
         "UK DEFRA 2024 v1.1 'Hotel stay' Singapore: 24.500000 kg CO2e/room-night"),

        # Category 7: Granular Employee Commuting factors (UK DEFRA 2024 & EPA Hub 2025)
        (SRC_DEFRA, 7, "Commute", "car_hybrid", "km",
         defra_car_hybrid,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - Hybrid"),
        (SRC_DEFRA, 7, "Commute", "car_cng", "km",
         defra_car_cng,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - CNG"),
        (SRC_DEFRA, 7, "Commute", "car_lpg", "km",
         defra_car_lpg,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - LPG"),
        (SRC_DEFRA, 7, "Commute", "car_phev", "km",
         defra_car_phev,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' + 'EVs' Average Plug-in Hybrid (fuel + electricity + T&D)"),
        (SRC_DEFRA, 7, "Commute", "car_unknown", "km",
         defra_car_unknown,
         "UK DEFRA 2024 v1.1 'Passenger vehicles' Average car - Unknown fuel"),
        (SRC_DEFRA, 7, "Commute", "light_rail_tram", "passenger-km",
         defra_tram,
         "UK DEFRA 2024 v1.1 'Business travel- land' Light rail and tram"),
        (SRC_DEFRA, 7, "Commute", "local_bus_uk", "passenger-km",
         defra_bus_avg,
         "UK DEFRA 2024 v1.1 'Business travel- land' Average local bus"),
        (SRC_EPA, 7, "Commute", "commuter_rail", "passenger-km",
         epa_t10["Commuter Rail D"],
         "EPA Hub 2025 Table 10 'Commuter Rail': 0.133983 kg CO2e/passenger-mile / 1.609344 km/mi"),
        (SRC_EPA, 7, "Commute", "motorcycle_us", "km",
         epa_t10["Motorcycle"],
         "EPA Hub 2025 Table 10 'Motorcycle': 0.375468 kg CO2e/vehicle-mile / 1.609344 km/mi"),
        (SRC_DEFRA, 7, "Commute", "homeworking", "hour",
         defra_homeworking_hr,
         "UK DEFRA 2024 v1.1 'Homeworking' (office equipment + heating): 0.333780 kg CO2e/FTE working hour"),
    ]

    return [
        {
            "source_name": s,
            "scope_category": sc,
            "category_name": cn,
            "activity_type": at,
            "unit": u,
            "co2e_factor": f,
            "provenance": p,
        }
        for s, sc, cn, at, u, f, p in factors
    ]


def sync_to_database(factors: list[dict], changed_by: str = "xyz@gmail.com") -> dict:
    """Upsert data_sources and emission_factors in PostgreSQL and log updates to factor_change_logs."""
    ensure_factor_logs_table()
    conn = get_connection()
    updated_count = 0
    inserted_count = 0
    unchanged_count = 0

    sources_meta = [
        ("EPA GHG Emission Factors Hub", 2025, "https://www.epa.gov/climateleadership/ghg-emission-factors-hub"),
        ("UK DEFRA Conversion Factors", 2024, "https://www.gov.uk/government/publications/greenhouse-gas-reporting-conversion-factors-2024"),
        ("EPA WARM v15.2", 2020, "https://www.epa.gov/warm"),
    ]

    try:
        with conn.cursor() as cur:
            source_map = {}
            for s_name, s_year, s_url in sources_meta:
                cur.execute("SELECT id FROM data_sources WHERE source_name = %s;", (s_name,))
                row = cur.fetchone()
                if row:
                    sid = int(row[0])
                    cur.execute(
                        "UPDATE data_sources SET version_year = %s, url = %s WHERE id = %s;",
                        (s_year, s_url, sid),
                    )
                else:
                    cur.execute(
                        "INSERT INTO data_sources (source_name, version_year, url) VALUES (%s, %s, %s) RETURNING id;",
                        (s_name, s_year, s_url),
                    )
                    sid = int(cur.fetchone()[0])
                source_map[s_name] = sid

            for item in factors:
                sid = source_map[item["source_name"]]
                new_dec = Decimal(f"{item['co2e_factor']:.6f}")
                cur.execute(
                    "SELECT factor_id, source_id, unit, co2e_factor FROM emission_factors WHERE activity_type = %s;",
                    (item["activity_type"],),
                )
                existing = cur.fetchone()
                if existing:
                    fid, old_sid, old_unit, old_dec = int(existing[0]), int(existing[1]), str(existing[2]), existing[3]
                    if old_dec != new_dec or old_sid != sid or old_unit != item["unit"]:
                        cur.execute(
                            """
                            UPDATE emission_factors
                            SET source_id = %s,
                                scope_category = %s,
                                category_name = %s,
                                unit = %s,
                                co2e_factor = %s
                            WHERE factor_id = %s;
                            """,
                            (sid, item["scope_category"], item["category_name"], item["unit"], new_dec, fid),
                        )
                        if old_dec != new_dec:
                            cur.execute(
                                """
                                INSERT INTO factor_change_logs
                                    (factor_id, activity_type, old_factor, new_factor, changed_by, reason)
                                VALUES (%s, %s, %s, %s, %s, %s);
                                """,
                                (fid, item["activity_type"], old_dec, new_dec, changed_by, item["provenance"]),
                            )
                        updated_count += 1
                    else:
                        unchanged_count += 1
                else:
                    cur.execute(
                        """
                        INSERT INTO emission_factors
                            (source_id, scope_category, category_name, activity_type, unit, co2e_factor)
                        VALUES (%s, %s, %s, %s, %s, %s);
                        """,
                        (sid, item["scope_category"], item["category_name"], item["activity_type"], item["unit"], new_dec),
                    )
                    inserted_count += 1

        conn.commit()
    finally:
        conn.close()

    return {
        "updated": updated_count,
        "inserted": inserted_count,
        "unchanged": unchanged_count,
        "total": len(factors),
    }


if __name__ == "__main__":
    extracted = extract_all_factors()
    summary = sync_to_database(extracted)
    print(f"Sync complete: {summary}")
