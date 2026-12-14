import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import streamlit as st
import pandas as pd
import altair as alt
from app.config import MAX_FILE_SIZE_MB, MAX_FILE_SIZE_BYTES
from app.init_db import init_database
from app.services.table_service import process_uploaded_bytes
from app.services.auth_service import (
    register_user,
    authenticate_user,
    ensure_default_admin,
    create_session,
    verify_session,
    revoke_session,
)
from app.services.db_service import (
    log_upload_batch,
    fetch_upload_batches,
    fetch_emission_factors,
    fetch_activities_and_emissions,
    fetch_review_items,
    update_emission_factor,
    fetch_factor_change_logs,
)
from app.services.calculation_service import (
    ingest_and_calculate_tables,
    resolve_review_activity,
)

init_database()

st.set_page_config(
    page_title="Scope 3 ESG Carbon Platform",
    page_icon="🌐",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ── Corporate ESG Light + Deep-Navy Theme (Updapt-inspired) ──
def inject_platform_css(is_auth: bool = False):
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');

        html, body, [class*="css"] {
            font-family: 'Poppins', -apple-system, BlinkMacSystemFont, sans-serif;
            color: #15294E;
        }
        #MainMenu, footer, header[data-testid="stHeader"] { visibility: hidden; height: 0; }
        button[data-testid="stSidebarCollapseButton"] { display: none !important; }
        section[data-testid="stSidebar"] {
            transform: none !important;
            visibility: visible !important;
            min-width: 270px !important;
        }
        .stApp {
            background-color: #FFFFFF;
        }
        .block-container {
            padding-top: 2.2rem !important;
            padding-bottom: 3rem !important;
            max-width: 1240px;
        }

        /* Deep Navy Sidebar */
        section[data-testid="stSidebar"] {
            background: linear-gradient(180deg, #162A4F 0%, #10203D 100%) !important;
            border-right: 1px solid #E2E8F0;
        }
        section[data-testid="stSidebar"] * {
            color: #E2E8F0 !important;
        }
        section[data-testid="stSidebar"] div[role="radiogroup"] > label > div:first-child {
            display: none !important;
        }
        section[data-testid="stSidebar"] div[role="radiogroup"] > label {
            padding: 10px 14px !important;
            margin-bottom: 5px !important;
            border-radius: 9px !important;
            border: 1px solid transparent;
            transition: all 0.16s ease;
            width: 100%;
            cursor: pointer;
            background: transparent;
        }
        section[data-testid="stSidebar"] div[role="radiogroup"] > label:hover {
            background: rgba(255, 255, 255, 0.08) !important;
        }
        section[data-testid="stSidebar"] div[role="radiogroup"] > label[data-checked="true"],
        section[data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {
            background: #4F75E8 !important;
            border: 1px solid #698BF2 !important;
            box-shadow: 0 4px 12px rgba(79, 117, 232, 0.35);
        }
        section[data-testid="stSidebar"] div.stButton > button {
            background: rgba(255, 255, 255, 0.08) !important;
            border: 1px solid rgba(255, 255, 255, 0.2) !important;
            color: #FFFFFF !important;
            border-radius: 8px !important;
            font-weight: 500 !important;
        }
        section[data-testid="stSidebar"] div.stButton > button:hover {
            background: rgba(255, 255, 255, 0.16) !important;
        }

        /* Sidebar Brand & User Card */
        .sidebar-brand {
            background: linear-gradient(135deg, #4F75E8 0%, #3859C7 100%);
            margin: -1rem -1rem 1.2rem -1rem;
            padding: 22px 20px 20px 20px;
            border-bottom-right-radius: 28px;
        }
        .sidebar-brand-name {
            font-size: 20px; font-weight: 700; color: #FFFFFF !important;
            letter-spacing: -0.01em; line-height: 1.15;
        }
        .sidebar-brand-tag {
            font-size: 11px; color: rgba(255,255,255,0.82) !important;
            margin-top: 2px;
        }
        .sidebar-user-box {
            background: rgba(255,255,255,0.06);
            border: 1px solid rgba(255,255,255,0.12);
            border-radius: 11px;
            padding: 12px 14px;
            margin-bottom: 16px;
        }
        .role-badge {
            display: inline-block;
            padding: 2px 8px;
            border-radius: 999px;
            font-size: 10px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            background: rgba(79, 117, 232, 0.35);
            color: #FFFFFF !important;
        }

        /* Top Corner Blue Wave Banner for Auth Page */
        .auth-topbar {
            display: flex; align-items: center; justify-content: space-between;
            margin-bottom: 28px; padding-bottom: 14px;
            border-bottom: 1px solid #EEF2F8;
        }
        .auth-logo-pill {
            display: inline-flex; align-items: center; gap: 12px;
            background: linear-gradient(135deg, #4364DB 0%, #5B7DF0 100%);
            color: #FFFFFF;
            padding: 14px 28px 14px 22px;
            border-radius: 0 28px 28px 14px;
            box-shadow: 0 8px 22px rgba(67, 100, 219, 0.22);
        }
        .auth-hero-title {
            font-size: 32px; font-weight: 700; color: #15294E;
            margin: 8px 0 12px 0; letter-spacing: -0.02em;
        }
        .auth-hero-lead {
            font-size: 14.5px; color: #64748B; line-height: 1.65;
            margin-bottom: 20px;
        }
        .esg-bullet {
            display: flex; align-items: flex-start; gap: 12px;
            margin-bottom: 13px; font-size: 13.8px; color: #1E293B; line-height: 1.5;
        }
        .esg-dot {
            width: 18px; height: 18px; min-width: 18px;
            border-radius: 50%;
            background: rgba(79, 117, 232, 0.18);
            display: flex; align-items: center; justify-content: center;
            margin-top: 2px;
        }
        .esg-dot::after {
            content: ""; width: 8px; height: 8px;
            border-radius: 50%; background: #4F75E8;
        }

        /* Page Headers */
        .page-eyebrow {
            font-size: 11px; font-weight: 600; text-transform: uppercase;
            letter-spacing: 0.08em; color: #4F75E8; margin-bottom: 3px;
        }
        .page-title {
            font-size: 26px; font-weight: 700; color: #15294E;
            margin: 0 0 4px 0; letter-spacing: -0.02em;
        }
        .page-subtitle {
            font-size: 13.5px; color: #64748B; margin-bottom: 22px;
        }

        /* KPI Cards */
        .kpi-navy {
            background: linear-gradient(135deg, #162A4F 0%, #1F3A6D 100%);
            border-radius: 14px; padding: 20px 22px; color: #FFFFFF;
            box-shadow: 0 8px 22px rgba(22, 42, 79, 0.14);
        }
        .kpi-royal {
            background: linear-gradient(135deg, #4364DB 0%, #5B7DF0 100%);
            border-radius: 14px; padding: 20px 22px; color: #FFFFFF;
            box-shadow: 0 8px 22px rgba(67, 100, 219, 0.2);
        }
        .kpi-light {
            background: #FFFFFF;
            border: 1px solid #E2E8F0;
            border-radius: 14px; padding: 20px 22px; color: #15294E;
            box-shadow: 0 4px 16px rgba(21, 41, 78, 0.04);
        }
        .kpi-lbl-dark { font-size: 12.5px; color: rgba(255,255,255,0.82); font-weight: 500; margin-bottom: 6px; }
        .kpi-val-dark { font-size: 27px; font-weight: 700; color: #FFFFFF; margin: 0; line-height: 1.15; }
        .kpi-sub-dark { font-size: 11.5px; color: rgba(255,255,255,0.72); margin-top: 6px; }

        .kpi-lbl-light { font-size: 12.5px; color: #64748B; font-weight: 500; margin-bottom: 6px; }
        .kpi-val-light { font-size: 27px; font-weight: 700; color: #15294E; margin: 0; line-height: 1.15; }
        .kpi-sub-light { font-size: 11.5px; color: #64748B; margin-top: 6px; }

        /* Bordered Containers & Buttons */
        div[data-testid="stVerticalBlockBorderWrapper"] {
            background: #FFFFFF !important;
            border: 1px solid #E2E8F0 !important;
            border-radius: 14px !important;
            box-shadow: 0 4px 18px rgba(21, 41, 78, 0.04);
            padding: 8px !important;
        }
        button[kind="primary"] {
            background-color: #4F75E8 !important;
            border-color: #4F75E8 !important;
            color: #FFFFFF !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        button[kind="primary"]:hover {
            background-color: #3D62D4 !important;
            border-color: #3D62D4 !important;
        }

        /* Metadata & Classification Pills */
        .meta-pill {
            display: inline-block;
            background: #F1F5F9;
            border: 1px solid #E2E8F0;
            border-radius: 7px;
            padding: 3px 10px;
            font-size: 12px;
            color: #334155;
            margin-right: 8px;
            font-family: 'JetBrains Mono', monospace;
        }
        .cat-badge {
            display: inline-flex; align-items: center; gap: 7px;
            padding: 7px 14px; border-radius: 9px;
            font-size: 13px; font-weight: 600;
            margin: 6px 8px 6px 0;
        }
        .cat-travel  { background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE; }
        .cat-commute { background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }
        .cat-waste   { background: #FFFBEB; color: #B45309; border: 1px solid #FDE68A; }

        .reason-box {
            background: #F8FAFC;
            border-left: 3px solid #4F75E8;
            padding: 10px 14px;
            border-radius: 0 8px 8px 0;
            font-size: 13px;
            color: #334155;
            margin-top: 8px;
        }
        .recent-item {
            padding: 11px 12px;
            border-radius: 10px;
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            margin-bottom: 9px;
            display: flex; justify-content: space-between; align-items: center;
        }
        .recent-name { font-size: 13px; font-weight: 600; color: #15294E; }
        .recent-rows {
            font-size: 11.5px; font-family: 'JetBrains Mono', monospace;
            color: #3859C7; background: #EEF2FF;
            padding: 3px 9px; border-radius: 999px; font-weight: 500;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if is_auth:
        st.markdown(
            """
            <style>
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) label,
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) button[data-baseweb="tab"] p {
                color: #15294E !important;
                font-weight: 500 !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )


def render_header(eyebrow: str, title: str, subtitle: str):
    st.markdown(
        f"""
        <div class="page-eyebrow">{eyebrow}</div>
        <h1 class="page-title">{title}</h1>
        <div class="page-subtitle">{subtitle}</div>
        """,
        unsafe_allow_html=True,
    )


def _complete_login(user_dict: dict):
    """Store user in session_state and persist an opaque session handle (backed by 30-min JWT) in query params."""
    st.session_state["user"] = user_dict
    st.query_params.clear()
    st.query_params["sid"] = create_session(user_dict)
    st.rerun()


# ── Authentication Page (2-Column Split matching ESG Reference) ──
def show_auth_page():
    ensure_default_admin()
    inject_platform_css(is_auth=True)

    left_col, right_col = st.columns([1.15, 1], gap="large")

    with left_col:
        st.markdown(
            """
            <h1 class="auth-hero-title">Scope 3 ESG Data Management</h1>
            <p class="auth-hero-lead">
                Streamline corporate sustainability reporting with automated activity ingestion,
                AI-driven Scope 3 classification, and an auditable PostgreSQL emissions ledger.
            </p>
            <div style="font-size:13.5px;font-weight:600;color:#15294E;margin-bottom:14px;">
                With this platform, your team can:
            </div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Ingest and validate multi-format operational files (CSV, Excel, Word) with ease.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Automatically classify Scope 3 Categories 5 (Waste), 6 (Business Travel), and 7 (Employee Commuting).</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Visualize sustainability KPIs and emission factor coverage through analytical dashboards.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Maintain standardized emission factors aligned with EPA GHG Hub and UK DEFRA repositories.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Audit, trace, and verify every uploaded dataset across the entire ESG reporting workflow.</div></div>
            """,
            unsafe_allow_html=True,
        )

    with right_col:
        with st.container(border=True):
            login_tab, signup_tab = st.tabs(["Login", "Sign Up"])

            with login_tab:
                with st.form("login_form"):
                    email = st.text_input("Work Email *", placeholder="john.smith@gmail.com")
                    password = st.text_input("Password *", type="password", placeholder="Enter your password")
                    submitted = st.form_submit_button("Login", use_container_width=True, type="primary")
                    if submitted:
                        if not email.strip().lower().endswith("@gmail.com"):
                            st.error("Please enter a valid @gmail.com address.")
                        else:
                            ok, result = authenticate_user(email, password)
                            if ok:
                                _complete_login(result)
                            else:
                                st.error(result)

            with signup_tab:
                with st.form("signup_form"):
                    c_n1, c_n2 = st.columns(2)
                    with c_n1:
                        first_name = st.text_input("First Name *", placeholder="John")
                    with c_n2:
                        last_name = st.text_input("Last Name *", placeholder="Smith")
                    email = st.text_input("Work Email *", placeholder="john.smith@gmail.com")
                    c_pw1, c_pw2 = st.columns(2)
                    with c_pw1:
                        password = st.text_input("Password *", type="password", placeholder="Min. 6 characters")
                    with c_pw2:
                        confirm_pw = st.text_input("Confirm Password *", type="password", placeholder="Re-enter password")
                    submitted = st.form_submit_button("Create Account", use_container_width=True, type="primary")
                    if submitted:
                        full_name = f"{first_name.strip()} {last_name.strip()}".strip()
                        if password != confirm_pw:
                            st.error("Passwords do not match.")
                        else:
                            ok, result = register_user(full_name, email, password, None, role="employee")
                            if ok:
                                _complete_login(result)
                            else:
                                st.error(result)


# ── Detail Drawers (Popups) ──
def _dialog_stat_card(col, label: str, value: str):
    col.markdown(
        f"<div style='background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:12px 14px;height:100%;'>"
        f"<div style='font-size:11.5px;color:#64748B;font-weight:500;'>{label}</div>"
        f"<div style='font-size:19px;font-weight:700;color:#15294E;margin-top:3px;word-break:break-word;'>{value}</div></div>",
        unsafe_allow_html=True,
    )


@st.dialog("Upload Batch Details", width="large")
def show_batch_details(row):
    conf_val = row.get("confidence_score")
    conf_txt = f"{float(conf_val):.0%}" if pd.notna(conf_val) and conf_val is not None else "—"
    c1, c2, c3 = st.columns([0.8, 1.5, 0.9])
    _dialog_stat_card(c1, "Batch", f"#{row['batch_id']}")
    _dialog_stat_card(c2, "Category", str(row.get("detected_category") or "—"))
    _dialog_stat_card(c3, "Confidence", conf_txt)
    st.write("")
    ts_str = pd.to_datetime(row["upload_timestamp"]).strftime("%d %b %Y · %I:%M %p") if row.get("upload_timestamp") else "—"
    st.markdown(f"**File Name:** {row['filename']}")
    st.markdown(f"**Total Records:** {int(row['total_records']):,} rows")
    st.markdown(f"**File Size:** {row['file_size_bytes'] / 1024:.1f} KB ({row['file_size_bytes']:,} bytes)")
    st.markdown(f"**Uploaded On:** {ts_str}")
    st.markdown(f"**SHA-256 Fingerprint:** `{row['file_hash_sha256']}`")
    st.markdown("**Detected Columns:**")
    st.json(row["raw_columns"])


@st.dialog("Emission Factor Details", width="large")
def show_factor_details(row):
    c1, c2 = st.columns(2)
    _dialog_stat_card(c1, "Scope Category", f"Category {row['scope_category']}")
    _dialog_stat_card(c2, "CO₂e Factor", f"{float(row['co2e_factor']):.4f} kg / {row['unit']}")
    st.write("")
    st.markdown(f"**Category:** {row['category_name']}")
    st.markdown(f"**Activity Type:** {str(row['activity_type']).replace('_', ' ').title()}")
    st.markdown(f"**Source Repository:** {row['source_name']} ({row['version_year']})")
    if row.get("url"):
        st.markdown(f"**Official Reference:** {row['url']}")


@st.dialog("Activity & Emission Details", width="large")
def show_activity_details(row):
    std_v = float(row["standard_value"] or 0)
    std_u = row.get("standard_unit") or ""
    fac_v = float(row["co2e_factor"] or 0)
    co2_v = float(row["total_co2e_kg"] or 0)
    c1, c2, c3 = st.columns([0.8, 1.2, 1.1])
    _dialog_stat_card(c1, "Activity", f"#{row['activity_id']}")
    _dialog_stat_card(c2, "Factor Recorded", f"#{row['factor_id']} ({fac_v:.4f})")
    _dialog_stat_card(c3, "Calculated CO₂e", f"{co2_v:,.2f} kg")
    st.write("")
    st.markdown(f"**Calculation:** `{std_v:,.2f} {std_u} × {fac_v:.4f} kg/{row.get('factor_unit', std_u)} = {co2_v:,.4f} kg CO₂e`")
    st.markdown(f"**Batch:** #{row['batch_id']}  ·  **Category:** Scope 3 Category {row['detected_category']}")
    st.markdown(f"**Activity Type:** {str(row['activity_type']).replace('_', ' ').title()}  ·  **Date:** {row['date_occurred'] or '—'}")
    st.markdown(f"**Department:** {row['department'] or '—'}  ·  **Entity:** {row['employee_or_entity'] or '—'}")
    st.markdown("**Original Row Data:**")
    st.json(row["raw_payload"] or {})


@st.dialog("Resolve Review List Item", width="large")
def show_review_details(row):
    cur_user = st.session_state.get("user") or {}
    cur_is_admin = cur_user.get("role") == "admin"
    st.markdown(f"**Activity #{row['activity_id']}** from `{row['filename']}` (Batch #{row['batch_id']})")
    st.warning(f"Reason routed to review: {row['review_reason']}")
    st.markdown("**Original Row Data:**")
    st.json(row["raw_payload"] or {})

    df_fac = fetch_emission_factors()
    if not df_fac.empty:
        st.divider()
        st.markdown("##### Assign Emission Factor & Calculate")
        with st.form(f"resolve_form_{row['activity_id']}"):
            fac_opts = {
                f"#{r['factor_id']} · Cat {r['scope_category']} · {str(r['activity_type']).replace('_', ' ').title()} ({float(r['co2e_factor']):.4f} kg/{r['unit']})": int(r["factor_id"])
                for _, r in df_fac.iterrows()
            }
            chosen_label = st.selectbox("Select Matching Emission Factor", list(fac_opts.keys()))
            default_val = float(row["standard_value"]) if pd.notna(row["standard_value"]) and row["standard_value"] is not None and float(row["standard_value"]) >= 0 else 0.0
            std_val = st.number_input("Standardized Value (in factor's unit)", min_value=0.0, value=default_val, format="%.4f")
            if st.form_submit_button("Approve & Calculate CO₂e", type="primary", use_container_width=True):
                resolve_review_activity(
                    int(row["activity_id"]),
                    fac_opts[chosen_label],
                    std_val,
                    user_email=cur_user.get("email"),
                    is_admin=cur_is_admin,
                )
                st.success("Row calculated and moved to Activities & Emissions!")
                st.rerun()


# ── Dashboard View ──
def show_dashboard(user_email: str, is_admin: bool):
    df_batches = fetch_upload_batches(user_email=user_email, is_admin=is_admin)
    df_fac = fetch_emission_factors()
    df_act = fetch_activities_and_emissions(user_email=user_email, is_admin=is_admin)

    total_co2e_kg = float(df_act["total_co2e_kg"].fillna(0).sum()) if not df_act.empty else 0.0
    total_batches = len(df_batches)
    total_activities = len(df_act)
    total_factors = len(df_fac)

    render_header(
        "ESG Analytics",
        "Scope 3 Emissions Overview",
        "Consolidated metrics across Categories 5 (Waste), 6 (Business Travel), and 7 (Employee Commuting).",
    )

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown(
            f"""
            <div class="kpi-navy">
                <div class="kpi-lbl-dark">Total CO₂e Footprint</div>
                <p class="kpi-val-dark">{total_co2e_kg:,.2f} <span style="font-size:14px;font-weight:500;">kg</span></p>
                <div class="kpi-sub-dark">{total_co2e_kg/1000:,.3f} metric tonnes CO₂e</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k2:
        st.markdown(
            f"""
            <div class="kpi-royal">
                <div class="kpi-lbl-dark">Ingested Batches</div>
                <p class="kpi-val-dark">{total_batches}</p>
                <div class="kpi-sub-dark">Verified SHA-256 file logs</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k3:
        st.markdown(
            f"""
            <div class="kpi-light">
                <div class="kpi-lbl-light">Activities Tracked</div>
                <p class="kpi-val-light">{total_activities}</p>
                <div class="kpi-sub-light">Normalized staging records</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with k4:
        st.markdown(
            f"""
            <div class="kpi-light">
                <div class="kpi-lbl-light">Active Emission Factors</div>
                <p class="kpi-val-light">{total_factors}</p>
                <div class="kpi-sub-light">EPA 2025 &amp; UK DEFRA factors</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.write("")
    left_col, right_col = st.columns([1.85, 1])

    with left_col:
        with st.container(border=True):
            st.markdown("##### Emissions by Scope 3 Category")
            if not df_act.empty and df_act["total_co2e_kg"].fillna(0).sum() > 0:
                cat_names = {5: "Cat 5 · Waste", 6: "Cat 6 · Travel", 7: "Cat 7 · Commute"}
                chart_df = df_act.copy()
                chart_df["total_co2e_kg"] = pd.to_numeric(chart_df["total_co2e_kg"], errors="coerce").fillna(0.0)
                chart_df["Category"] = chart_df["detected_category"].map(cat_names).fillna("Other")
                grouped = chart_df.groupby("Category", as_index=False)["total_co2e_kg"].sum()
                y_col, y_title = "total_co2e_kg:Q", "Total CO₂e (kg)"
                st.caption("Calculated greenhouse gas emissions by GHG Protocol category.")
            else:
                grouped = df_fac.groupby("category_name", as_index=False)["factor_id"].count()
                grouped.columns = ["Category", "Factors"]
                y_col, y_title = "Factors:Q", "Configured Factors"
                st.caption("No activity emissions calculated yet — displaying active emission factor count per category.")

            chart = (
                alt.Chart(grouped)
                .mark_bar(
                    cornerRadiusTopLeft=8,
                    cornerRadiusTopRight=8,
                    size=52,
                    color="#4F75E8",
                )
                .encode(
                    x=alt.X(
                        "Category:N",
                        axis=alt.Axis(labelAngle=0, labelColor="#15294E", labelFontSize=12, tickSize=0),
                        title="",
                    ),
                    y=alt.Y(
                        y_col,
                        axis=alt.Axis(labelColor="#64748B", gridColor="#EEF2F8"),
                        title=y_title,
                    ),
                    tooltip=["Category", alt.Tooltip(y_col, title=y_title)],
                )
                .properties(height=290)
                .configure_view(strokeWidth=0)
                .configure(background="transparent")
            )
            st.altair_chart(chart, use_container_width=True)

    with right_col:
        with st.container(border=True):
            st.markdown("##### Recent Uploads")
            st.caption("Latest datasets registered in PostgreSQL.")
            if df_batches.empty:
                st.markdown(
                    """
                    <div style="padding:36px 16px;text-align:center;color:#64748B;font-size:13px;">
                        No datasets ingested yet.<br/>Open <b>Upload &amp; Classify</b> to ingest a file.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                for _, row in df_batches.head(6).iterrows():
                    st.markdown(
                        f"""
                        <div class="recent-item">
                            <span class="recent-name">{row['filename']}</span>
                            <span class="recent-rows">{row['total_records']} rows</span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )


# ── Session Restoration & Routing ──
if "token" in st.query_params:
    st.query_params.clear()

if "user" not in st.session_state and "sid" in st.query_params:
    restored = verify_session(st.query_params["sid"])
    if restored:
        st.session_state["user"] = restored
    else:
        st.query_params.clear()
        st.warning("Your 30-minute session expired. Please sign in again.")

if "user" not in st.session_state:
    show_auth_page()
    st.stop()

inject_platform_css(is_auth=False)
user = st.session_state["user"]
is_admin = user.get("role") == "admin"

with st.sidebar:
    st.markdown(
        """
        <div class="sidebar-brand">
            <div class="sidebar-brand-name">FrugalScientific</div>
            <div class="sidebar-brand-tag">An ESG Reporting Platform</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    role_txt = "Admin" if is_admin else "Employee"
    st.markdown(
        f"""
        <div class="sidebar-user-box">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:3px;">
                <span style="font-size:13.5px;font-weight:600;color:#FFFFFF !important;">{user['full_name']}</span>
                <span class="role-badge">{role_txt}</span>
            </div>
            <div style="font-size:11.5px;opacity:0.8;">{user['email']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if is_admin:
        nav_options = [
            "Emission Factors",
            "Factor Change Logs",
            "Review List",
            "Dashboard",
            "Upload & Classify",
            "Upload Batches",
            "Activities & Emissions",
        ]
    else:
        nav_options = [
            "Dashboard",
            "Upload & Classify",
            "Activities & Emissions",
            "Review List",
            "Upload Batches",
        ]

    page = st.radio("NAVIGATION", nav_options)
    st.write("")
    if st.button("Sign Out", use_container_width=True):
        if "sid" in st.query_params:
            revoke_session(st.query_params["sid"])
        st.session_state.pop("user", None)
        st.session_state.pop("session_upload_cards", None)
        st.session_state.pop("processed_upload_keys", None)
        st.query_params.clear()
        st.rerun()


if page == "Dashboard":
    show_dashboard(user_email=user["email"], is_admin=is_admin)

elif page == "Upload & Classify":
    render_header(
        "Data Ingestion",
        "Upload & Classify Activity Files",
        f"Supported formats: CSV, XLSX, XLS, DOCX (up to {MAX_FILE_SIZE_MB} MB). Automatically classified into Scope 3 categories.",
    )

    with st.container(border=True):
        uploaded_files = st.file_uploader(
            label="Select activity files to ingest",
            type=["csv", "xlsx", "xls", "docx"],
            accept_multiple_files=True,
        )

    session_cards = st.session_state.setdefault("session_upload_cards", [])
    seen_keys = st.session_state.setdefault("processed_upload_keys", set())

    if uploaded_files:
        for file in uploaded_files:
            if file.size == 0:
                st.warning(f"'{file.name}' is empty (0 bytes). Skipping.")
                continue
            if file.size > MAX_FILE_SIZE_BYTES:
                mb = file.size / (1024 * 1024)
                st.error(f"'{file.name}' is {mb:.1f} MB — exceeds the {MAX_FILE_SIZE_MB} MB limit.")
                continue

            upload_key = getattr(file, "file_id", f"{file.name}_{file.size}")
            if upload_key not in seen_keys:
                file_bytes = file.getvalue()
                with st.spinner(f"Processing '{file.name}' (table extraction, classification, column mapping & CO₂e calculation)..."):
                    try:
                        parsed = process_uploaded_bytes(file.name, file_bytes)
                    except Exception as err:
                        st.error(f"Could not parse '{file.name}': {err}")
                        continue

                    batch_id = None
                    calc_summary = None
                    if parsed["has_table"]:
                        df_tmp = parsed["primary_df"]
                        all_tbls = parsed["tables"]
                        clf_tmp = parsed["classification"]
                        total_rows_all = sum(int(t["calc_df"].shape[0]) for t in all_tbls)
                        combined_cols = []
                        for t_item in all_tbls:
                            for col_name in t_item["calc_df"].columns.tolist():
                                if col_name not in combined_cols:
                                    combined_cols.append(col_name)
                        try:
                            batch_id = log_upload_batch(
                                file.name,
                                df_tmp,
                                file_bytes,
                                user["email"],
                                detected_category=clf_tmp["categories"],
                                confidence_score=clf_tmp["confidence"],
                                decided_by=clf_tmp["decided_by"],
                                total_records_override=total_rows_all,
                                all_columns=combined_cols,
                            )
                            if clf_tmp["categories"] != "Unknown":
                                calc_summary = ingest_and_calculate_tables(
                                    batch_id=batch_id,
                                    tables=all_tbls,
                                )
                        except Exception as db_err:
                            st.warning(f"Database logging error: {db_err}")

                    seen_keys.add(upload_key)
                    session_cards.insert(
                        0,
                        {
                            "upload_key": upload_key,
                            "filename": file.name,
                            "size_bytes": file.size,
                            "parsed": parsed,
                            "batch_id": batch_id,
                            "calc_summary": calc_summary,
                        },
                    )

    if session_cards:
        top_bar_l, top_bar_r = st.columns([5, 1])
        with top_bar_r:
            if st.button("Clear Results", use_container_width=True):
                st.session_state["session_upload_cards"] = []
                st.rerun()

        for card in session_cards:
            upload_key = card["upload_key"]
            parsed = card["parsed"]
            batch_id = card["batch_id"]
            calc_summary = card["calc_summary"]

            with st.container(border=True):
                st.markdown(f"#### {card['filename']}")

                if not parsed["has_table"]:
                    st.warning(parsed["message"])
                    continue

                df = parsed["primary_df"]
                all_tables = parsed["tables"]
                clf = parsed["classification"]

                total_rows_card = sum(int(t["calc_df"].shape[0]) for t in all_tables)
                batch_pill = f"<span class='meta-pill'>Batch #{batch_id}</span>" if batch_id else ""
                tables_pill = (
                    f"<span class='meta-pill'>{len(all_tables)} tables extracted</span>"
                    if len(all_tables) > 1
                    else ""
                )
                st.markdown(
                    f"""
                    <div style="margin: 6px 0 10px 0;">
                        {batch_pill}
                        <span class="meta-pill">{card['size_bytes'] / 1024:.1f} KB</span>
                        <span class="meta-pill">{total_rows_card} rows</span>
                        <span class="meta-pill">{df.shape[1]} columns</span>
                        {tables_pill}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                if parsed["primary_title"]:
                    st.caption(f"Note: *{parsed['primary_title']}*")

                if st.toggle("Preview Extracted Table", value=True, key=f"preview_{upload_key}"):
                    if len(all_tables) == 1:
                        st.dataframe(df, use_container_width=True, hide_index=True)
                    else:
                        tab_labels = [f"Table {t['index']} ({len(t['df'])} rows)" for t in all_tables]
                        t_tabs = st.tabs(tab_labels)
                        for t_tab, t_info in zip(t_tabs, all_tables):
                            with t_tab:
                                if t_info["title"]:
                                    st.caption(f"Skipped title rows: *{t_info['title']}*")
                                st.dataframe(t_info["df"], use_container_width=True, hide_index=True)

                category = clf["categories"]
                conf_pct = f"{float(clf['confidence']):.1%}" if clf.get("confidence") is not None else "—"
                reason = clf["reason"]

                badge_styles = {
                    "Travel": ("cat-travel", "Category 6 · Business Travel"),
                    "Commute": ("cat-commute", "Category 7 · Employee Commuting"),
                    "Waste": ("cat-waste", "Category 5 · Waste Generated in Operations"),
                }

                conf_pill_html = (
                    f"<span class='meta-pill' style='padding:7px 12px;font-weight:600;color:#15294E;'>"
                    f"Confidence: {conf_pct}</span>"
                )

                detected = [c.strip() for c in category.split(",")]
                if category == "Unknown" or not detected:
                    st.markdown(f"<div style='margin:6px 0;'>{conf_pill_html}</div>", unsafe_allow_html=True)
                    st.warning("Category: Unknown — could not map this file to Scope 3 Categories 5, 6, or 7.")
                else:
                    badges_html = "".join(
                        f"<span class='cat-badge {badge_styles[c][0]}'>{badge_styles[c][1]}</span>"
                        for c in detected
                        if c in badge_styles
                    )
                    st.markdown(f"<div>{badges_html}{conf_pill_html}</div>", unsafe_allow_html=True)
                    if len(detected) > 1:
                        st.caption("Multi-category dataset detected — contains mixed Scope 3 records.")

                if reason:
                    st.markdown(
                        f"<div class='reason-box'><b>Classification Rationale:</b> {reason}</div>",
                        unsafe_allow_html=True,
                    )

                if calc_summary:
                    st.write("")
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Calculated Rows", calc_summary["calculated_rows"])
                    m2.metric("Total CO₂e Calculated", f"{calc_summary['total_co2e_kg']:,.2f} kg")
                    m3.metric("Routed to Review List", calc_summary["review_rows"])

                    if st.toggle("Show Column Mapping", value=False, key=f"colmap_{upload_key}"):
                        t_sums = calc_summary.get("table_summaries") or []
                        if len(t_sums) > 1:
                            map_tabs = st.tabs([f"Table {ts['table_index']} ({ts['category']})" for ts in t_sums])
                            for m_tab, ts in zip(map_tabs, t_sums):
                                with m_tab:
                                    mapped_pairs = [
                                        {"Standard Schema Field": k.replace("_", " ").title(), "Matched File Column": v or "—"}
                                        for k, v in ts["column_mapping"].items()
                                    ]
                                    st.dataframe(pd.DataFrame(mapped_pairs), use_container_width=True, hide_index=True)
                        else:
                            mapped_pairs = [
                                {"Standard Schema Field": k.replace("_", " ").title(), "Matched File Column": v or "—"}
                                for k, v in calc_summary["column_mapping"].items()
                            ]
                            st.dataframe(pd.DataFrame(mapped_pairs), use_container_width=True, hide_index=True)

elif page == "Upload Batches":
    render_header(
        "Source File Audit",
        "Upload Batches",
        "Select any row to inspect its SHA-256 fingerprint, size, category, confidence, and detected column schema.",
    )
    df_batches = fetch_upload_batches(user_email=user["email"], is_admin=is_admin)
    with st.container(border=True):
        if df_batches.empty:
            st.info("No upload batches logged yet.")
        else:
            display_batches = pd.DataFrame({
                "Batch #": df_batches["batch_id"].apply(lambda x: f"#{x}"),
                "File Name": df_batches["filename"],
                "Category": df_batches["detected_category"].fillna("—"),
                "Confidence": df_batches["confidence_score"].apply(
                    lambda c: f"{float(c):.0%}" if pd.notna(c) and c is not None else "—"
                ),
                "Records": df_batches["total_records"].apply(lambda x: f"{int(x):,} rows"),
                "File Size": df_batches["file_size_bytes"].apply(lambda b: f"{b / 1024:.1f} KB"),
                "Uploaded On": pd.to_datetime(df_batches["upload_timestamp"]).dt.strftime("%d %b %Y · %I:%M %p"),
            })
            event = st.dataframe(
                display_batches,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_batch_details(df_batches.iloc[event.selection.rows[0]].to_dict())

elif page == "Activities & Emissions":
    render_header(
        "Results Ledger",
        "Standardized Activities & Calculated Emissions",
        "Every calculated row records its exact emission factor ID, converted standard value, and CO₂e output.",
    )
    df_act = fetch_activities_and_emissions(user_email=user["email"], is_admin=is_admin)
    with st.container(border=True):
        if df_act.empty:
            st.info("No calculated emissions recorded yet. Upload an activity file in Upload & Classify.")
        else:
            display_act = pd.DataFrame({
                "Activity #": df_act["activity_id"].apply(lambda x: f"#{x}"),
                "Batch #": df_act["batch_id"].apply(lambda x: f"#{x}"),
                "Scope": df_act["detected_category"].apply(lambda c: f"Category {c}"),
                "Activity Type": df_act["activity_type"].astype(str).str.replace("_", " ").str.title(),
                "Standard Value": df_act.apply(
                    lambda r: f"{float(r['standard_value'] or 0):,.2f} {r['standard_unit'] or ''}", axis=1
                ),
                "Factor Recorded": df_act.apply(
                    lambda r: f"#{r['factor_id']} ({float(r['co2e_factor']):.4f} kg/{r['factor_unit']})", axis=1
                ),
                "Total CO₂e": df_act["total_co2e_kg"].fillna(0).apply(lambda v: f"{float(v):,.2f} kg"),
            })
            event = st.dataframe(
                display_act,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_activity_details(df_act.iloc[event.selection.rows[0]].to_dict())

elif page == "Review List":
    render_header(
        "Exception Handling",
        "Review List (Unmatched or Incomplete Rows)",
        "Rows where no emission factor matched or the numeric value/unit needed manual verification. Click any row to assign a factor.",
    )
    df_rev = fetch_review_items(user_email=user["email"], is_admin=is_admin)
    with st.container(border=True):
        if df_rev.empty:
            st.success("Review List is clear — all ingested activity rows matched an emission factor.")
        else:
            display_rev = pd.DataFrame({
                "Activity #": df_rev["activity_id"].apply(lambda x: f"#{x}"),
                "Batch #": df_rev["batch_id"].apply(lambda x: f"#{x}"),
                "File Name": df_rev["filename"],
                "Raw Activity": df_rev["activity_type"],
                "Converted Value": df_rev.apply(
                    lambda r: f"{float(r['standard_value']):,.2f} {r['standard_unit'] or ''}"
                    if pd.notna(r["standard_value"]) and r["standard_value"] is not None
                    else "—",
                    axis=1,
                ),
                "Reason for Review": df_rev["review_reason"],
            })
            event = st.dataframe(
                display_rev,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_review_details(df_rev.iloc[event.selection.rows[0]].to_dict())

elif page == "Emission Factors" and is_admin:
    render_header(
        "Reference Repository",
        "Scope 3 Emission Factors",
        "Official EPA GHG Hub & UK DEFRA conversion factors. Select any row to view source metadata.",
    )
    df_fac = fetch_emission_factors()
    with st.container(border=True):
        if df_fac.empty:
            st.info("No emission factors found.")
        else:
            display_fac = pd.DataFrame({
                "Factor #": df_fac["factor_id"].apply(lambda x: f"#{x}"),
                "Scope": df_fac["scope_category"].apply(lambda c: f"Category {c}"),
                "Category": df_fac["category_name"],
                "Activity Type": df_fac["activity_type"].astype(str).str.replace("_", " ").str.title(),
                "Unit": df_fac["unit"],
                "CO₂e Factor": df_fac["co2e_factor"].apply(lambda v: f"{float(v):.4f} kg"),
            })
            event = st.dataframe(
                display_fac,
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_factor_details(df_fac.iloc[event.selection.rows[0]].to_dict())

    if is_admin and not df_fac.empty:
        st.write("")
        with st.container(border=True):
            st.markdown("##### Update Emission Factor (Administrator)")
            st.caption("Updates are written to PostgreSQL and logged in Factor Change Logs.")
            with st.form("edit_factor_form"):
                factor_options = {
                    f"#{r['factor_id']} · {str(r['activity_type']).replace('_', ' ').title()} (Current: {float(r['co2e_factor']):.4f} kg / {r['unit']})": int(r["factor_id"])
                    for _, r in df_fac.iterrows()
                }
                c_f1, c_f2 = st.columns([2, 1])
                with c_f1:
                    selected_label = st.selectbox("Select Factor", list(factor_options.keys()))
                with c_f2:
                    new_val = st.number_input("New CO₂e Factor (kg/unit)", min_value=0.0, format="%.6f")
                reason = st.text_input("Reason for Change", placeholder="e.g. Updated to EPA 2025 Hub revision")
                if st.form_submit_button("Update Factor", type="primary"):
                    update_emission_factor(factor_options[selected_label], new_val, user["email"], reason)
                    st.success("Emission factor updated and logged.")
                    st.rerun()

elif page == "Factor Change Logs" and is_admin:
    render_header(
        "Governance & Audit",
        "Emission Factor Change Logs",
        "Audit trail of administrator updates to Scope 3 emission factors.",
    )
    df_logs = fetch_factor_change_logs()
    with st.container(border=True):
        if df_logs.empty:
            st.info("No emission factor changes have been logged yet.")
        else:
            display_logs = pd.DataFrame({
                "Log #": df_logs["log_id"].apply(lambda x: f"#{x}"),
                "Factor #": df_logs["factor_id"].apply(lambda x: f"#{x}"),
                "Activity Type": df_logs["activity_type"].astype(str).str.replace("_", " ").str.title(),
                "Previous Value": df_logs["old_factor"].apply(lambda v: f"{float(v):.4f} kg"),
                "Updated Value": df_logs["new_factor"].apply(lambda v: f"{float(v):.4f} kg"),
                "Updated By": df_logs["changed_by"],
                "Justification": df_logs["reason"].fillna("—"),
                "Updated On": pd.to_datetime(df_logs["changed_at"]).dt.strftime("%d %b %Y · %I:%M %p"),
            })
            st.dataframe(display_logs, use_container_width=True, hide_index=True)
