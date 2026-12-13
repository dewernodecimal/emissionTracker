import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import streamlit as st
import pandas as pd
import altair as alt
from docx import Document
from app.config import MAX_FILE_SIZE_MB, MAX_FILE_SIZE_BYTES
from app.services.classifier_service import classify_dataset
from app.services.auth_service import (
    register_user,
    authenticate_user,
    authenticate_admin,
    ensure_default_admin,
    create_access_token,
    verify_access_token,
)
from app.services.db_service import (
    log_upload_batch,
    fetch_upload_batches,
    fetch_emission_factors,
    fetch_activities_and_emissions,
    update_emission_factor,
    fetch_factor_change_logs,
)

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
        # Style the right-hand auth container in deep navy (#162A4F) with crisp white inputs, matching the Updapt card
        st.markdown(
            """
            <style>
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) div[data-testid="stVerticalBlockBorderWrapper"] {
                background: #162A4F !important;
                border: 1px solid #1E3A6D !important;
                border-radius: 16px !important;
                padding: 18px 20px !important;
                box-shadow: 0 14px 34px rgba(22, 42, 79, 0.18) !important;
            }
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) label,
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) button[data-baseweb="tab"] p,
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) .stCaption {
                color: #E2E8F0 !important;
            }
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) input {
                background-color: #FFFFFF !important;
                color: #15294E !important;
                border-radius: 7px !important;
            }
            div[data-testid="stHorizontalBlock"] > div:nth-child(2) div[data-baseweb="select"] > div {
                background-color: #FFFFFF !important;
                color: #15294E !important;
                border-radius: 7px !important;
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


# ── Word (.docx) & File Loaders ──
def read_docx(file):
    doc = Document(file)
    if doc.tables:
        all_rows, headers = [], None
        for table in doc.tables:
            for i, row in enumerate(table.rows):
                cells = [cell.text.strip() for cell in row.cells]
                if i == 0 and headers is None:
                    headers = cells
                elif cells != headers:
                    all_rows.append(cells)
        if headers and all_rows:
            return pd.DataFrame(all_rows, columns=headers)

    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    if paragraphs:
        return pd.DataFrame({"document_text": paragraphs})
    return pd.DataFrame()


def load_file(file):
    if file.size == 0:
        st.warning(f"'{file.name}' is empty. Skipping.")
        return None
    if file.size > MAX_FILE_SIZE_BYTES:
        mb = file.size / (1024 * 1024)
        st.error(f"'{file.name}' is {mb:.1f} MB — exceeds the {MAX_FILE_SIZE_MB} MB limit.")
        return None
    try:
        if file.name.endswith(".csv"):
            df = pd.read_csv(file)
        elif file.name.endswith((".xlsx", ".xls")):
            df = pd.read_excel(file)
        elif file.name.endswith(".docx"):
            df = read_docx(file)
        else:
            st.error(f"'{file.name}' is not a supported file type.")
            return None
    except Exception as e:
        st.error(f"Could not read '{file.name}'. It may be corrupted. Error: {e}")
        return None

    if df.empty:
        st.warning(f"'{file.name}' contains no data. Skipping.")
        return None
    if len(df.columns) == 0:
        st.warning(f"'{file.name}' has no columns. Skipping.")
        return None
    return df


def _complete_login(user_dict: dict):
    """Store user in session_state and persist a 30-min JWT in query params."""
    st.session_state["user"] = user_dict
    st.query_params["token"] = create_access_token(user_dict)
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
            login_tab, signup_tab, admin_tab = st.tabs(
                ["Employee Login", "Sign Up", "Admin Login"]
            )

            with login_tab:
                with st.form("login_form"):
                    email = st.text_input("Work Email *", placeholder="john.smith@gmail.com")
                    password = st.text_input("Password *", type="password", placeholder="Enter your password")
                    submitted = st.form_submit_button("Sign In", use_container_width=True, type="primary")
                    if submitted:
                        if not email.strip().lower().endswith("@gmail.com"):
                            st.error("Please enter a valid @gmail.com address.")
                        else:
                            ok, result = authenticate_user(email, password)
                            if ok:
                                if result.get("role") == "admin":
                                    st.error("Invalid email or password.")
                                else:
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
                    department = st.selectbox(
                        "Department",
                        ["", "IT", "Operations", "HR", "Sales", "Finance"],
                    )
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
                            ok, result = register_user(full_name, email, password, department, role="employee")
                            if ok:
                                _complete_login(result)
                            else:
                                st.error(result)

            with admin_tab:
                st.caption("Authorized administrator access only.")
                with st.form("admin_login_form"):
                    admin_email = st.text_input("Administrator Email *", placeholder="xyz@gmail.com")
                    admin_password = st.text_input("Password *", type="password", placeholder="Enter admin password")
                    admin_submitted = st.form_submit_button("Admin Sign In", use_container_width=True, type="primary")
                    if admin_submitted:
                        ok, result = authenticate_admin(admin_email, admin_password)
                        if ok:
                            _complete_login(result)
                        else:
                            st.error(result)


# ── Detail Drawers (Popups) ──
@st.dialog("Upload Batch Details")
def show_batch_details(row):
    c1, c2 = st.columns(2)
    c1.metric("Batch ID", f"#{row['batch_id']}")
    c2.metric("Total Records", row["total_records"])
    st.markdown(f"**Filename:** `{row['filename']}`")
    st.markdown(f"**File Size:** `{row['file_size_bytes']:,}` bytes")
    st.markdown(f"**Uploaded At:** {row['upload_timestamp']}")
    st.markdown(f"**SHA-256 Fingerprint:** `{row['file_hash_sha256']}`")
    st.markdown("**Detected Schema Columns:**")
    st.json(row["raw_columns"])


@st.dialog("Emission Factor Details")
def show_factor_details(row):
    c1, c2 = st.columns(2)
    c1.metric("Scope Category", f"Category {row['scope_category']}")
    c2.metric("CO₂e Factor", f"{row['co2e_factor']} kg/{row['unit']}")
    st.markdown(f"**Category Name:** {row['category_name']}")
    st.markdown(f"**Activity Join Key:** `{row['activity_type']}`")
    st.markdown(f"**Repository Source:** {row['source_name']} ({row['version_year']})")
    if row.get("url"):
        st.markdown(f"**Official Reference:** {row['url']}")


@st.dialog("Activity & Emission Details")
def show_activity_details(row):
    c1, c2 = st.columns(2)
    c1.metric("Activity ID", f"#{row['activity_id']}")
    c2.metric("Calculated CO₂e", f"{row['total_co2e_kg']} kg")
    st.markdown(f"**Batch ID:** `#{row['batch_id']}`  ·  **Category:** Scope 3 Cat {row['detected_category']}")
    st.markdown(f"**Activity Type:** `{row['activity_type']}`  ·  **Date:** {row['date_occurred']}")
    st.markdown(f"**Department:** {row['department']}  ·  **Entity:** {row['employee_or_entity']}")
    st.markdown(f"**Status:** `{row['status']}`  ·  **AI Confidence:** `{row['confidence_score']}`")
    st.markdown("**Raw Row Payload:**")
    st.json(row["raw_payload"] or {})


# ── Dashboard View ──
def show_dashboard():
    df_batches = fetch_upload_batches()
    df_fac = fetch_emission_factors()
    df_act = fetch_activities_and_emissions()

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
if "user" not in st.session_state and "token" in st.query_params:
    restored = verify_access_token(st.query_params["token"])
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
    dept_html = f"<div style='font-size:11px;opacity:0.75;margin-top:3px;'>Dept: {user['department']}</div>" if user.get("department") else ""
    st.markdown(
        f"""
        <div class="sidebar-user-box">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:3px;">
                <span style="font-size:13.5px;font-weight:600;color:#FFFFFF !important;">{user['full_name']}</span>
                <span class="role-badge">{role_txt}</span>
            </div>
            <div style="font-size:11.5px;opacity:0.8;">{user['email']}</div>
            {dept_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    nav_options = [
        "Dashboard",
        "Upload & Classify",
        "Upload Batches",
        "Activities & Emissions",
    ]
    if is_admin:
        nav_options.extend(["Emission Factors", "Factor Change Logs"])

    page = st.radio("NAVIGATION", nav_options)
    st.write("")
    if st.button("Sign Out", use_container_width=True):
        del st.session_state["user"]
        st.query_params.clear()
        st.rerun()


if page == "Dashboard":
    show_dashboard()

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

    if uploaded_files:
        for file in uploaded_files:
            file_bytes = file.getvalue()
            df = load_file(file)

            if df is not None:
                with st.container(border=True):
                    st.markdown(f"#### {file.name}")

                    batch_pill = ""
                    try:
                        batch_id = log_upload_batch(file.name, df, file_bytes, user["email"])
                        batch_pill = f"<span class='meta-pill'>Batch #{batch_id}</span>"
                    except Exception as db_err:
                        st.warning(f"Could not log batch to database: {db_err}")

                    st.markdown(
                        f"""
                        <div style="margin: 6px 0 12px 0;">
                            {batch_pill}
                            <span class="meta-pill">{file.size / 1024:.1f} KB</span>
                            <span class="meta-pill">{df.shape[0]} rows</span>
                            <span class="meta-pill">{df.shape[1]} columns</span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    if st.toggle("Preview Data", key=f"preview_{file.name}"):
                        st.dataframe(df.head(10), use_container_width=True, hide_index=True)

                    with st.spinner("Classifying dataset..."):
                        try:
                            result = classify_dataset(df)
                            category = result["categories"]
                            reason = result["reason"]
                        except Exception as e:
                            category, reason = "Unknown", ""
                            st.error(f"AI classification failed: {e}")

                    badge_styles = {
                        "Travel": ("cat-travel", "Category 6 · Business Travel"),
                        "Commute": ("cat-commute", "Category 7 · Employee Commuting"),
                        "Waste": ("cat-waste", "Category 5 · Waste Generated in Operations"),
                    }

                    detected = [c.strip() for c in category.split(",")]
                    if category == "Unknown" or not detected:
                        st.warning("Could not map this file to Scope 3 Categories 5, 6, or 7.")
                    else:
                        badges_html = "".join(
                            f"<span class='cat-badge {badge_styles[c][0]}'>{badge_styles[c][1]}</span>"
                            for c in detected
                            if c in badge_styles
                        )
                        st.markdown(f"<div>{badges_html}</div>", unsafe_allow_html=True)
                        if len(detected) > 1:
                            st.caption("Multi-category dataset detected — contains mixed Scope 3 records.")

                    if reason:
                        st.markdown(
                            f"<div class='reason-box'><b>Classification Rationale:</b> {reason}</div>",
                            unsafe_allow_html=True,
                        )

elif page == "Upload Batches":
    render_header(
        "Source File Audit",
        "Upload Batches",
        "Select any row to inspect its SHA-256 fingerprint, size, and detected column schema.",
    )
    df_batches = fetch_upload_batches()
    with st.container(border=True):
        if df_batches.empty:
            st.info("No upload batches logged yet.")
        else:
            event = st.dataframe(
                df_batches[["batch_id", "filename", "total_records", "file_size_bytes", "upload_timestamp"]],
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_batch_details(df_batches.iloc[event.selection.rows[0]].to_dict())

elif page == "Activities & Emissions":
    render_header(
        "Normalized Ledger",
        "Standardized Activities & Calculated Emissions",
        "Select any record to inspect its normalized fields, confidence score, and raw JSON payload.",
    )
    df_act = fetch_activities_and_emissions()
    with st.container(border=True):
        if df_act.empty:
            st.info("No standardized activities or calculated emissions recorded yet.")
        else:
            event = st.dataframe(
                df_act[["activity_id", "batch_id", "detected_category", "activity_type", "date_occurred", "total_co2e_kg"]],
                use_container_width=True,
                hide_index=True,
                on_select="rerun",
                selection_mode="single-row",
            )
            if event.selection.rows:
                show_activity_details(df_act.iloc[event.selection.rows[0]].to_dict())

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
            event = st.dataframe(
                df_fac[["factor_id", "scope_category", "category_name", "activity_type", "unit", "co2e_factor"]],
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
                    f"#{r['factor_id']} · {r['activity_type']} (Current: {r['co2e_factor']} kg/{r['unit']})": int(r["factor_id"])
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
            st.dataframe(df_logs, use_container_width=True, hide_index=True)
