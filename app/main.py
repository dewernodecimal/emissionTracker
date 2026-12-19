import sys
import os
import io
import time
import html

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import streamlit as st
import pandas as pd
import altair as alt
from app.config import GEMINI_DATA_SHARING_ENABLED, MAX_FILE_SIZE_MB, MAX_FILE_SIZE_BYTES
from app.init_db import init_database
from app.logger import get_logger, make_error_ref
from app.services.api_client import (
    JWTAuthError,
    APIPermissionError,
    APIRequestError,
    api_login,
    api_signup,
    api_verify_email,
    api_resend_verification,
    api_refresh_session,
    api_validate_me,
    api_logout,
    api_get_dashboard_kpis,
    api_get_dashboard_by_category,
    api_get_recent_uploads,
    api_ingest_file,
    api_list_batches,
    api_get_batch_activities,
    api_delete_batch,
    api_list_emissions,
    api_list_outcomes,
    api_get_emission_detail,
    api_list_review_items,
    api_resolve_review_item,
    api_delete_review_item,
    api_list_factors,
    api_update_factor,
    api_list_factor_logs,
    api_list_user_logs,
    api_log_ui_event,
)

_ui_log = get_logger("ui")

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
        section[data-testid="stSidebar"] div.stButton > button {
            border-radius: 10px !important;
            padding: 9px 14px !important;
            font-weight: 500 !important;
            font-size: 13.5px !important;
            justify-content: flex-start !important;
            text-align: left !important;
            width: 100% !important;
            transition: all 0.16s ease !important;
            margin-bottom: 2px !important;
        }
        section[data-testid="stSidebar"] div.stButton > button > div,
        section[data-testid="stSidebar"] div.stButton > button [data-testid="stMarkdownContainer"] {
            justify-content: flex-start !important;
            text-align: left !important;
            width: 100% !important;
        }
        section[data-testid="stSidebar"] div.stButton > button [data-testid="stMarkdownContainer"] p {
            text-align: left !important;
        }
        section[data-testid="stSidebar"] div.stButton > button[kind="secondary"] {
            background: transparent !important;
            border: 1px solid transparent !important;
            color: rgba(226, 232, 240, 0.92) !important;
        }
        section[data-testid="stSidebar"] div.stButton > button[kind="secondary"]:hover {
            background: rgba(255, 255, 255, 0.08) !important;
            color: #FFFFFF !important;
        }
        section[data-testid="stSidebar"] div.stButton > button[kind="primary"] {
            background: rgba(255, 255, 255, 0.16) !important;
            border: 1px solid rgba(255, 255, 255, 0.24) !important;
            color: #FFFFFF !important;
            font-weight: 600 !important;
            box-shadow: 0 4px 12px rgba(10, 20, 40, 0.22) !important;
        }
        .nav-group-divider {
            border-top: 1px solid rgba(255, 255, 255, 0.12);
            margin: 12px 2px 10px 2px;
        }
        .nav-group-title {
            font-size: 12px;
            font-weight: 600;
            color: rgba(255, 255, 255, 0.72) !important;
            letter-spacing: 0.02em;
            margin: 0 0 6px 6px;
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
        .jwt-badge {
            display: inline-block;
            margin-top: 7px;
            padding: 2px 8px;
            border-radius: 6px;
            font-size: 10.5px;
            font-family: 'JetBrains Mono', monospace;
            background: rgba(16, 185, 129, 0.18);
            border: 1px solid rgba(16, 185, 129, 0.38);
            color: #A7F3D0 !important;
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
        .math-basis-box {
            background: #F0F5FF;
            border: 1px solid #C7D7FE;
            border-left: 4px solid #3859C7;
            padding: 12px 16px;
            border-radius: 8px;
            font-size: 13px;
            color: #1E293B;
            margin-top: 10px;
            line-height: 1.6;
        }
        .math-col-code {
            display: inline-block;
            background: #FFFFFF;
            border: 1px solid #BFDBFE;
            border-radius: 5px;
            padding: 1px 8px;
            font-family: 'JetBrains Mono', monospace;
            font-size: 12px;
            font-weight: 600;
            color: #1D4ED8;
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


def _complete_jwt_login(access_token: str, refresh_token: str | None = None):
    """Store access_token and refresh_token strictly in server-side session_state (never in URL query params)."""
    st.session_state["jwt_token"] = access_token
    if refresh_token:
        st.session_state["refresh_token"] = refresh_token
    st.session_state.pop("auth_error_notice", None)
    st.session_state.pop("pending_verification_email", None)
    st.session_state.pop("dev_verification_hint", None)
    st.query_params.clear()
    st.rerun()


def _invalidate_jwt_and_redirect(notice: str = "Your session expired or was revoked. Please sign in again."):
    """Clear invalid/expired JWT state and force re-authentication."""
    st.session_state.pop("jwt_token", None)
    st.session_state.pop("refresh_token", None)
    st.session_state.pop("session_upload_cards", None)
    st.session_state.pop("processed_upload_keys", None)
    st.query_params.clear()
    st.session_state["auth_error_notice"] = notice
    st.rerun()


# ── Authentication Page (Login, Sign Up & Email Verification via FastAPI) ──
def show_auth_page():
    inject_platform_css(is_auth=True)

    notice = st.session_state.pop("auth_error_notice", None)
    if notice:
        st.warning(notice)

    left_col, right_col = st.columns([1.15, 1], gap="large")

    with left_col:
        st.markdown(
            """
            <h1 class="auth-hero-title">Scope 3 ESG Data Management</h1>
            <p class="auth-hero-lead">
                Streamline corporate sustainability reporting with automated activity ingestion,
                AI-driven Scope 3 classification, and a JWT-protected PostgreSQL emissions ledger.
            </p>
            <div style="font-size:13.5px;font-weight:600;color:#15294E;margin-bottom:14px;">
                With this platform, your team can:
            </div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Ingest and validate multi-format operational files (CSV, Excel, Word) with ease.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Automatically classify Scope 3 Categories 5 (Waste), 6 (Business Travel), and 7 (Employee Commuting).</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Visualize sustainability KPIs and emission factor coverage through analytical dashboards.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Maintain standardized emission factors aligned with EPA GHG Hub, UK DEFRA, and EPA WARM repositories.</div></div>
            <div class="esg-bullet"><div class="esg-dot"></div><div>Enforce signed JWT Bearer authentication, email verification, and role-based access across every action.</div></div>
            """,
            unsafe_allow_html=True,
        )

    with right_col:
        with st.container(border=True):
            pending_email = st.session_state.get("pending_verification_email")
            if pending_email:
                st.markdown("#### Verify Your Email Address")
                st.caption(f"Enter the 6-digit verification code sent to **{pending_email}**.")
                dev_hint = st.session_state.get("dev_verification_hint")
                if dev_hint:
                    st.info(f"Local Dev Mode (SMTP not configured) — Verification Code: **`{dev_hint}`**")

                with st.form("verify_email_form"):
                    otp_code = st.text_input("6-Digit Verification Code *", max_chars=6, placeholder="123456")
                    v_sub = st.form_submit_button("Verify & Activate Account", type="primary", use_container_width=True)
                    if v_sub:
                        try:
                            v_resp = api_verify_email(pending_email, otp_code.strip())
                            _complete_jwt_login(v_resp["access_token"], v_resp.get("refresh_token"))
                        except (JWTAuthError, APIRequestError) as err:
                            st.error(str(err))

                vc1, vc2 = st.columns(2)
                with vc1:
                    if st.button("Resend Code", use_container_width=True):
                        try:
                            r_resp = api_resend_verification(pending_email)
                            if r_resp.get("dev_verification_code"):
                                st.session_state["dev_verification_hint"] = r_resp["dev_verification_code"]
                            st.success("A new verification code has been issued.")
                            st.rerun()
                        except APIRequestError as err:
                            st.error(str(err))
                with vc2:
                    if st.button("Back to Login", use_container_width=True):
                        st.session_state.pop("pending_verification_email", None)
                        st.session_state.pop("dev_verification_hint", None)
                        st.rerun()
                return

            login_tab, signup_tab = st.tabs(["Login", "Sign Up"])

            with login_tab:
                with st.form("login_form"):
                    email = st.text_input("Work Email *", placeholder="john.smith@company.com")
                    password = st.text_input("Password *", type="password", placeholder="Enter your password")
                    submitted = st.form_submit_button("Login", use_container_width=True, type="primary")
                    if submitted:
                        if not re.match(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", email.strip().lower()):
                            st.error("Please enter a valid email address.")
                        else:
                            try:
                                auth_resp = api_login(email, password)
                                _complete_jwt_login(auth_resp["access_token"], auth_resp.get("refresh_token"))
                            except (JWTAuthError, APIRequestError) as err:
                                err_txt = str(err)
                                st.error(err_txt)
                                if "verification required" in err_txt.lower():
                                    st.session_state["pending_verification_email"] = email.strip().lower()
                                    st.rerun()

            with signup_tab:
                with st.form("signup_form"):
                    c_n1, c_n2 = st.columns(2)
                    with c_n1:
                        first_name = st.text_input("First Name *", placeholder="John")
                    with c_n2:
                        last_name = st.text_input("Last Name *", placeholder="Smith")
                    email = st.text_input("Work Email *", placeholder="john.smith@company.com")
                    c_pw1, c_pw2 = st.columns(2)
                    with c_pw1:
                        password = st.text_input("Password *", type="password", placeholder="Min. 8 characters")
                    with c_pw2:
                        confirm_pw = st.text_input("Confirm Password *", type="password", placeholder="Re-enter password")
                    submitted = st.form_submit_button("Create Account", use_container_width=True, type="primary")
                    if submitted:
                        full_name = f"{first_name.strip()} {last_name.strip()}".strip()
                        if password != confirm_pw:
                            st.error("Passwords do not match.")
                        else:
                            try:
                                auth_resp = api_signup(full_name, email, password)
                                if auth_resp.get("verification_required"):
                                    st.session_state["pending_verification_email"] = auth_resp.get("email") or email.strip().lower()
                                    st.session_state["dev_verification_hint"] = auth_resp.get("dev_verification_code")
                                    st.rerun()
                                else:
                                    _complete_jwt_login(auth_resp["access_token"], auth_resp.get("refresh_token"))
                            except (JWTAuthError, APIRequestError) as err:
                                st.error(str(err))


# ── Detail Drawers (Popups — All Authenticated via Bearer JWT) ──
def _dialog_stat_card(col, label: str, value: str):
    col.markdown(
        f"<div style='background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:12px 14px;height:100%;'>"
        f"<div style='font-size:11.5px;color:#64748B;font-weight:500;'>{label}</div>"
        f"<div style='font-size:19px;font-weight:700;color:#15294E;margin-top:3px;word-break:break-word;'>{value}</div></div>",
        unsafe_allow_html=True,
    )


def _build_output_docx(
    filename: str,
    batch_id: int | None,
    category: str,
    calc_summary: dict,
    df_out: pd.DataFrame,
) -> bytes:
    """Generate a clean landscape Word (.docx) report containing the calculation basis and output table."""
    from docx import Document
    from docx.shared import Pt, Inches
    from docx.enum.section import WD_ORIENT

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    section.left_margin = Inches(0.5)
    section.right_margin = Inches(0.5)
    section.top_margin = Inches(0.5)
    section.bottom_margin = Inches(0.5)

    doc.add_heading(f"Scope 3 Calculation Output — {filename}", level=1)
    math_basis = calc_summary.get("math_basis") or {}
    doc.add_paragraph(
        f"Batch: #{batch_id or '—'}  |  Category: {category}  |  "
        f"Calculated Rows: {calc_summary.get('calculated_rows', 0)}  |  "
        f"Uncalculated Rows: {calc_summary.get('review_rows', 0)}  |  "
        f"Total CO2e: {float(calc_summary.get('total_co2e_kg', 0)):,.4f} kg  |  "
        f"Sent to Gemini: {calc_summary.get('gemini_records_count', 0)} / {len(df_out)} rows"
    )
    doc.add_paragraph(
        f"Math Column(s) Used: {math_basis.get('math_columns_summary', '—')}  |  "
        f"Activity Column(s): {math_basis.get('activity_columns_summary', '—')}  |  "
        f"Unit Detection: {math_basis.get('unit_source_summary', '—')}"
    )

    if not df_out.empty:
        table = doc.add_table(rows=1, cols=len(df_out.columns))
        table.style = "Table Grid"
        hdr_cells = table.rows[0].cells
        for i, col_name in enumerate(df_out.columns):
            hdr_cells[i].text = str(col_name)
            for run in hdr_cells[i].paragraphs[0].runs:
                run.bold = True
                run.font.size = Pt(8.5)

        for _, row in df_out.iterrows():
            row_cells = table.add_row().cells
            for i, col_name in enumerate(df_out.columns):
                val = row[col_name]
                row_cells[i].text = "" if pd.isna(val) else str(val)
                for run in row_cells[i].paragraphs[0].runs:
                    run.font.size = Pt(8)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _safe_log_ui_event(
    jwt_token: str,
    action_type: str,
    target_entity: str,
    target_id: str,
    details: str,
    status: str = "SUCCESS",
):
    try:
        api_log_ui_event(jwt_token, action_type, target_entity, target_id, details, status=status)
    except Exception:
        pass


@st.dialog("Upload Batch Details", width="large")
def show_batch_details(jwt_token: str, row: dict):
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

    try:
        batch_acts = api_get_batch_activities(jwt_token, int(row["batch_id"]))
    except JWTAuthError as err:
        _invalidate_jwt_and_redirect(str(err))
        return
    except APIRequestError:
        batch_acts = []

    if batch_acts:
        st.markdown("**Batch Calculated Outcomes:**")
        df_b_acts = pd.DataFrame([
            {
                "Row #": idx,
                "Activity": str(a.get("activity_type") or "—").replace("_", " "),
                "Math Column": a.get("math_column") or "—",
                "Unit": a.get("original_unit") or a.get("standard_unit") or "—",
                "Unit After Conversion": a.get("standard_unit") or "—",
                "Emission Factor Used": a.get("factor_used") or (
                    f"#{a['factor_id']} · {a['activity_type']} ({float(a['co2e_factor']):.6f} kg/{a.get('factor_unit') or a.get('standard_unit') or ''})"
                    if a.get("factor_id") is not None and a.get("co2e_factor") is not None
                    else "— (Not Calculated)"
                ),
                "How It's Calculated": a.get("calculation_formula") or (
                    f"Not calculated — {a['review_reason']}" if a.get("review_reason") else "—"
                ),
                "Emission Value (kg CO₂e)": (
                    f"{float(a['total_co2e_kg']):,.4f} kg" if a.get("total_co2e_kg") is not None else "— (Not Calculated)"
                ),
                "Sent to Gemini": "True" if bool(a.get("sent_to_gemini")) else "False",
            }
            for idx, a in enumerate(batch_acts, start=1)
        ])
        st.dataframe(df_b_acts, use_container_width=True, hide_index=True)

    with st.expander("Detected Raw Columns"):
        st.json(row["raw_columns"])

    st.divider()
    if st.button(
        f"Delete Batch #{row['batch_id']} ('{row['filename']}')",
        key=f"del_batch_btn_{row['batch_id']}",
        type="secondary",
        use_container_width=True,
    ):
        try:
            api_delete_batch(jwt_token, int(row["batch_id"]))
            st.success(f"Deleted Batch #{row['batch_id']} and logged deletion.")
            st.rerun()
        except JWTAuthError as err:
            _invalidate_jwt_and_redirect(str(err))
        except (APIPermissionError, APIRequestError) as err:
            st.error(str(err))


@st.dialog("Emission Factor Details", width="large")
def show_factor_details(row):
    c1, c2 = st.columns(2)
    _dialog_stat_card(c1, "Scope Category", f"Category {row['scope_category']}")
    _dialog_stat_card(c2, "CO₂e Factor", f"{float(row['co2e_factor']):.6f} kg / {row['unit']}")
    st.write("")
    st.markdown(f"**Category:** {row['category_name']}")
    st.markdown(f"**Activity Type:** {str(row['activity_type']).replace('_', ' ').title()}")
    st.markdown(f"**Source Repository:** {row['source_name']} ({row['version_year']})")
    if row.get("url"):
        st.markdown(f"**Official Reference:** {row['url']}")


@st.dialog("Activity & Emission Details", width="large")
def show_activity_details(jwt_token: str, activity_id: int):
    try:
        row = api_get_emission_detail(jwt_token, activity_id)
    except JWTAuthError as err:
        _invalidate_jwt_and_redirect(str(err))
        return
    except APIRequestError as err:
        st.error(str(err))
        return

    std_v = float(row["standard_value"] or 0)
    std_u = row.get("standard_unit") or ""
    fac_v = float(row["co2e_factor"] or 0)
    co2_v = float(row["total_co2e_kg"] or 0)
    sent_gem_str = "True" if bool(row.get("sent_to_gemini")) else "False"
    formula_txt = row.get("calculation_formula") or (
        f"{std_v:,.2f} {std_u} × {fac_v:.6f} kg/{row.get('factor_unit', std_u)} = {co2_v:,.4f} kg CO₂e"
    )
    c1, c2, c3, c4 = st.columns([0.8, 1.2, 1.1, 0.9])
    _dialog_stat_card(c1, "Activity", f"#{row['activity_id']}")
    _dialog_stat_card(c2, "Factor Recorded", f"#{row['factor_id']} ({fac_v:.4f})")
    _dialog_stat_card(c3, "Calculated CO₂e", f"{co2_v:,.2f} kg")
    _dialog_stat_card(c4, "Sent to Gemini", sent_gem_str)
    st.write("")
    st.markdown(f"**Math Column Used:** `{row.get('math_column') or '—'}`")
    st.markdown(f"**How It's Calculated:** `{formula_txt}`")
    st.markdown(f"**Batch:** #{row['batch_id']}  ·  **Category:** Scope 3 Category {row['detected_category']}")
    st.markdown(f"**Activity Type:** {str(row['activity_type']).replace('_', ' ').title()}  ·  **Date:** {row['date_occurred'] or '—'}")
    st.markdown(f"**Department:** {row['department'] or '—'}  ·  **Entity:** {row['employee_or_entity'] or '—'}")
    st.markdown("**Original Row Data:**")
    st.json(row.get("raw_payload") or {})


@st.dialog("Resolve Uncalculated / Unknown Row", width="large")
def show_review_resolution_dialog(jwt_token: str, row: dict):
    sent_gem_str = "True" if bool(row.get("sent_to_gemini")) else "False"
    st.markdown(
        f"**Activity #{row['activity_id']}** from `{row.get('filename') or '—'}` (Batch #{row['batch_id']})  ·  "
        f"**Math Column:** `{row.get('math_column') or '—'}`  ·  **Sent to Gemini:** `{sent_gem_str}`"
    )
    st.warning(f"Why it needs review: {row.get('review_reason') or 'Unmapped factor or category'}")
    st.markdown("**Original Row Data:**")
    st.json(row.get("raw_payload") or {})

    try:
        factors_list = api_list_factors(jwt_token)
    except JWTAuthError as err:
        _invalidate_jwt_and_redirect(str(err))
        return
    except APIRequestError as err:
        st.error(str(err))
        return

    if factors_list:
        df_fac = pd.DataFrame(factors_list)
        row_cat = row.get("detected_category")
        if pd.notna(row_cat) and row_cat in (5, 6, 7):
            df_fac["_match"] = (df_fac["scope_category"] != int(row_cat)).astype(int)
            df_fac = df_fac.sort_values(["_match", "scope_category", "activity_type"])

        st.divider()
        st.markdown("##### Assign Emission Factor & Calculate CO₂e")
        with st.form(f"resolve_review_form_{row['activity_id']}"):
            fac_opts = {
                f"#{r['factor_id']} · Cat {r['scope_category']} · {str(r['activity_type']).replace('_', ' ').title()} ({float(r['co2e_factor']):.6f} kg/{r['unit']})": int(r["factor_id"])
                for _, r in df_fac.iterrows()
            }
            chosen_label = st.selectbox("Select Matching Emission Factor", list(fac_opts.keys()))
            default_val = (
                float(row["standard_value"])
                if pd.notna(row.get("standard_value")) and row.get("standard_value") is not None and float(row["standard_value"]) >= 0
                else 0.0
            )
            std_val = st.number_input("Standardized Value (in factor's unit)", min_value=0.0, value=default_val, format="%.4f")
            c_sub, c_dis = st.columns([2, 1])
            with c_sub:
                approve_clicked = st.form_submit_button("Approve & Calculate CO₂e", type="primary", use_container_width=True)
            with c_dis:
                dismiss_clicked = st.form_submit_button("Dismiss Invalid Row", type="secondary", use_container_width=True)

            if approve_clicked:
                try:
                    api_resolve_review_item(jwt_token, int(row["activity_id"]), fac_opts[chosen_label], std_val)
                    st.success("Row calculated and promoted to Calculated Outcomes!")
                    st.rerun()
                except JWTAuthError as err:
                    _invalidate_jwt_and_redirect(str(err))
                except (APIPermissionError, APIRequestError) as err:
                    st.error(str(err))
            elif dismiss_clicked:
                try:
                    api_delete_review_item(jwt_token, int(row["activity_id"]))
                    st.success("Row dismissed and removed.")
                    st.rerun()
                except JWTAuthError as err:
                    _invalidate_jwt_and_redirect(str(err))
                except (APIPermissionError, APIRequestError) as err:
                    st.error(str(err))


# ── Dashboard View (100% JWT API Driven) ──
def show_dashboard(jwt_token: str):
    kpis = api_get_dashboard_kpis(jwt_token)
    by_cat_resp = api_get_dashboard_by_category(jwt_token)
    recent_uploads = api_get_recent_uploads(jwt_token, limit=6)

    total_co2e_kg = float(kpis["total_co2e_kg"])
    total_batches = int(kpis["ingested_batches"])
    total_activities = int(kpis["calculated_activities"])
    total_factors = int(kpis["active_emission_factors"])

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
                <div class="kpi-sub-dark">Uploaded activity file logs</div>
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
                <div class="kpi-sub-light">EPA 2025, WARM v15.2 &amp; DEFRA 2024</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.write("")
    left_col, right_col = st.columns([1.85, 1])

    with left_col:
        with st.container(border=True):
            st.markdown("##### Emissions by Scope 3 Category")
            grand_total = float(by_cat_resp.get("grand_total_co2e_kg", 0.0))
            if grand_total > 0:
                short_names = {5: "Cat 5 · Waste", 6: "Cat 6 · Travel", 7: "Cat 7 · Commute"}
                grouped = pd.DataFrame([
                    {
                        "Category": short_names.get(int(c["scope_category"]), f"Cat {c['scope_category']}"),
                        "total_co2e_kg": float(c["total_co2e_kg"]),
                    }
                    for c in by_cat_resp.get("categories", [])
                ])
                y_col, y_title = "total_co2e_kg:Q", "Total CO₂e (kg)"
                st.caption("Calculated greenhouse gas emissions by GHG Protocol category.")
            else:
                df_fac = pd.DataFrame(api_list_factors(jwt_token))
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
            if not recent_uploads:
                st.markdown(
                    """
                    <div style="padding:36px 16px;text-align:center;color:#64748B;font-size:13px;">
                        No datasets ingested yet.<br/>Open <b>Upload &amp; Classify</b> to ingest a file.
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                for row in recent_uploads:
                    st.markdown(
                        f"""
                        <div class="recent-item">
                            <span class="recent-name">{row['filename']}</span>
                            <span class="recent-rows">{row['total_records']} rows</span>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )


# ── Strict Per-Page / Per-Rerun JWT Validation & Sliding Refresh Gate (Never Uses URL Query Params) ──
if "token" in st.query_params or "sid" in st.query_params:
    st.query_params.clear()

jwt_token = st.session_state.get("jwt_token")
refresh_token = st.session_state.get("refresh_token")

if not jwt_token and refresh_token:
    try:
        refreshed = api_refresh_session(refresh_token)
        jwt_token = refreshed["access_token"]
        refresh_token = refreshed.get("refresh_token")
        st.session_state["jwt_token"] = jwt_token
        st.session_state["refresh_token"] = refresh_token
    except (JWTAuthError, APIRequestError):
        st.session_state.pop("refresh_token", None)

if not jwt_token:
    show_auth_page()
    st.stop()

try:
    user = api_validate_me(jwt_token)
except JWTAuthError:
    if refresh_token:
        try:
            refreshed = api_refresh_session(refresh_token)
            jwt_token = refreshed["access_token"]
            refresh_token = refreshed.get("refresh_token")
            st.session_state["jwt_token"] = jwt_token
            st.session_state["refresh_token"] = refresh_token
            user = api_validate_me(jwt_token)
        except (JWTAuthError, APIRequestError):
            _invalidate_jwt_and_redirect("Your session expired or was invalidated. Please sign in again.")
            st.stop()
    else:
        _invalidate_jwt_and_redirect("Your session expired or was invalidated. Please sign in again.")
        st.stop()

# Proactively rotate access token when within 10 minutes of expiry so active users never drop mid-task
exp_epoch = user.get("exp")
if exp_epoch and refresh_token and (exp_epoch - time.time()) < 600:
    try:
        refreshed = api_refresh_session(refresh_token)
        jwt_token = refreshed["access_token"]
        refresh_token = refreshed.get("refresh_token")
        st.session_state["jwt_token"] = jwt_token
        st.session_state["refresh_token"] = refresh_token
        user = refreshed.get("user") or user
    except (JWTAuthError, APIRequestError):
        pass

inject_platform_css(is_auth=False)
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

    nav_groups = [
        ("Overview", [
            ("Dashboard", ":material/dashboard:"),
        ]),
        ("Data & Emissions", [
            ("Upload & Classify", ":material/cloud_upload:"),
            ("Emissions Ledger", ":material/folder_open:"),
        ]),
    ]
    if is_admin:
        nav_groups.append((
            "Governance & Audit", [
                ("Emission Factors", ":material/tune:"),
                ("Factor Change Logs", ":material/history:"),
                ("User Activity Logs", ":material/receipt_long:"),
            ]
        ))

    allowed_pages = [label for _, items in nav_groups for label, _ in items]
    if st.session_state.get("current_page") not in allowed_pages:
        st.session_state["current_page"] = "Dashboard"

    for idx, (group_title, items) in enumerate(nav_groups):
        if idx > 0:
            st.markdown("<div class='nav-group-divider'></div>", unsafe_allow_html=True)
        st.markdown(f"<div class='nav-group-title'>{group_title}</div>", unsafe_allow_html=True)
        for label, icon_name in items:
            is_active = st.session_state["current_page"] == label
            if st.button(
                label,
                key=f"nav_{label}",
                icon=icon_name,
                type="primary" if is_active else "secondary",
                use_container_width=True,
            ):
                st.session_state["current_page"] = label
                st.rerun()

    page = st.session_state["current_page"]
    st.markdown("<div class='nav-group-divider'></div>", unsafe_allow_html=True)
    if st.button("Sign Out", icon=":material/logout:", type="secondary", use_container_width=True):
        try:
            api_logout(jwt_token, st.session_state.get("refresh_token"))
        except Exception:
            pass
        st.session_state.pop("jwt_token", None)
        st.session_state.pop("refresh_token", None)
        st.session_state.pop("current_page", None)
        st.session_state.pop("session_upload_cards", None)
        st.session_state.pop("processed_upload_keys", None)
        st.query_params.clear()
        st.rerun()


# ── JWT-Protected Page Router ──
try:
    if page == "Dashboard":
        show_dashboard(jwt_token=jwt_token)

    elif page == "Upload & Classify":
        render_header(
            "Data Ingestion",
            "Upload & Classify Activity Files",
            f"Supported formats: CSV, XLSX, XLS, DOCX (up to {MAX_FILE_SIZE_MB} MB). Ingested via JWT-authenticated API.",
        )

        with st.container(border=True):
            uploaded_files = st.file_uploader(
                label="Select activity files to ingest",
                type=["csv", "xlsx", "xls", "docx"],
                accept_multiple_files=True,
            )
            opt_c1, opt_c2 = st.columns(2)
            with opt_c1:
                allow_gemini_opt = st.toggle(
                    "Allow Gemini AI Fallback (PII Masked)",
                    value=bool(GEMINI_DATA_SHARING_ENABLED),
                    help="Personal names, emails, employee IDs, and departments are automatically redacted before any fallback sample is sent to Gemini.",
                )
            with opt_c2:
                allow_dup_opt = st.toggle(
                    "Allow Re-Uploading Duplicate Files",
                    value=False,
                    help="By default, identical files (matched by SHA-256) are blocked to prevent double-counting emissions.",
                )

        session_cards = st.session_state.setdefault("session_upload_cards", [])
        seen_keys = st.session_state.setdefault("processed_upload_keys", set())

        if uploaded_files:
            for file in uploaded_files:
                upload_key = getattr(file, "file_id", f"{file.name}_{file.size}")
                if file.size == 0:
                    st.warning(f"'{file.name}' is empty (0 bytes). Skipping.")
                    if upload_key not in seen_keys:
                        seen_keys.add(upload_key)
                        _safe_log_ui_event(
                            jwt_token, "UPLOAD_ERROR", "upload_file", file.name,
                            f"Skipped empty 0-byte file '{file.name}' in UI", status="FAILED",
                        )
                    continue
                if file.size > MAX_FILE_SIZE_BYTES:
                    mb = file.size / (1024 * 1024)
                    st.error(f"'{file.name}' is {mb:.1f} MB — exceeds the {MAX_FILE_SIZE_MB} MB limit.")
                    if upload_key not in seen_keys:
                        seen_keys.add(upload_key)
                        _safe_log_ui_event(
                            jwt_token, "UPLOAD_ERROR", "upload_file", file.name,
                            f"Skipped oversized file '{file.name}' ({mb:.1f} MB > {MAX_FILE_SIZE_MB} MB) in UI", status="FAILED",
                        )
                    continue

                if upload_key not in seen_keys:
                    file_bytes = file.getvalue()
                    with st.spinner(f"Ingesting '{file.name}' via JWT API (extraction, classification, column mapping & CO₂e calculation)..."):
                        try:
                            ingest_resp = api_ingest_file(
                                jwt_token,
                                file.name,
                                file_bytes,
                                allow_duplicate=allow_dup_opt,
                                allow_gemini=allow_gemini_opt,
                            )
                            card_payload = {
                                "upload_key": upload_key,
                                "filename": file.name,
                                "size_bytes": file.size,
                                "has_table": True,
                                "ingest": ingest_resp,
                            }
                        except APIRequestError as err:
                            if err.status_code == 422:
                                card_payload = {
                                    "upload_key": upload_key,
                                    "filename": file.name,
                                    "size_bytes": file.size,
                                    "has_table": False,
                                    "message": str(err),
                                }
                            elif err.status_code == 409:
                                seen_keys.add(upload_key)
                                st.warning(
                                    f"Duplicate upload blocked for '{file.name}': {err} "
                                    "(Enable 'Allow Re-Uploading Duplicate Files' above only if intentional.)"
                                )
                                continue
                            else:
                                seen_keys.add(upload_key)
                                st.error(f"Could not process '{file.name}': {err}")
                                continue

                        seen_keys.add(upload_key)
                        session_cards.insert(0, card_payload)

        if session_cards:
            top_bar_l, top_bar_r = st.columns([5, 1])
            with top_bar_r:
                if st.button("Clear Results", use_container_width=True):
                    st.session_state["session_upload_cards"] = []
                    st.rerun()

            for card in session_cards:
                upload_key = card["upload_key"]
                with st.container(border=True):
                    st.markdown(f"#### {card['filename']}")

                    if not card.get("has_table"):
                        st.warning(card.get("message", "No extractable table found."))
                        continue

                    ingest = card["ingest"]
                    batch_id = ingest.get("batch_id")
                    calc_summary = ingest.get("calculation")
                    tables_preview = ingest.get("tables_preview") or []
                    total_rows_card = int(ingest.get("total_rows", 0))
                    headers_count = len(ingest.get("headers") or [])
                    tables_count = int(ingest.get("tables_found", len(tables_preview)))

                    batch_pill = f"<span class='meta-pill'>Batch #{batch_id}</span>" if batch_id else ""
                    tables_pill = (
                        f"<span class='meta-pill'>{tables_count} tables extracted</span>"
                        if tables_count > 1
                        else ""
                    )
                    st.markdown(
                        f"""
                        <div style="margin: 6px 0 10px 0;">
                            {batch_pill}
                            <span class="meta-pill">{card['size_bytes'] / 1024:.1f} KB</span>
                            <span class="meta-pill">{total_rows_card} rows</span>
                            <span class="meta-pill">{headers_count} columns</span>
                            {tables_pill}
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    if ingest.get("skipped_title_text"):
                        st.caption(f"Note: *{ingest['skipped_title_text']}*")

                    if tables_preview and st.toggle("Preview Extracted Table", value=True, key=f"preview_{upload_key}"):
                        if len(tables_preview) == 1:
                            t0 = tables_preview[0]
                            df_p = pd.DataFrame(t0["rows"], columns=t0.get("columns") or None)
                            st.dataframe(df_p, use_container_width=True, hide_index=True)
                        else:
                            tab_labels = [f"Table {t['index']} ({len(t['rows'])} rows)" for t in tables_preview]
                            t_tabs = st.tabs(tab_labels)
                            for t_tab, t_info in zip(t_tabs, tables_preview):
                                with t_tab:
                                    if t_info.get("title"):
                                        st.caption(f"Skipped title rows: *{t_info['title']}*")
                                    df_t = pd.DataFrame(t_info["rows"], columns=t_info.get("columns") or None)
                                    st.dataframe(df_t, use_container_width=True, hide_index=True)

                    category = ingest.get("categories") or "Unknown"
                    conf_val = ingest.get("confidence")
                    conf_pct = f"{float(conf_val):.1%}" if conf_val is not None else "—"
                    reason = ingest.get("reason")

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
                        t_sums = calc_summary.get("table_summaries") or []
                        math_basis = calc_summary.get("math_basis") or {}
                        records_out = calc_summary.get("records") or []
                        gem_count = int(calc_summary.get("gemini_records_count", 0))

                        # Prominent Math Column Basis Callout
                        if len(t_sums) > 1:
                            basis_lines = []
                            for ts in t_sums:
                                mb = ts.get("math_basis") or {}
                                m_col = html.escape(str(mb.get("math_columns_summary") or "—"))
                                a_col = html.escape(str(mb.get("activity_columns_summary") or "—"))
                                u_src = html.escape(str(mb.get("unit_source_summary") or "—"))
                                basis_lines.append(
                                    f"<div><b>Table {ts['table_index']} ({html.escape(str(ts['category']))}):</b> "
                                    f"Math Column: <span class='math-col-code'>{m_col}</span> · "
                                    f"Activity Column: <span class='math-col-code'>{a_col}</span> · "
                                    f"Unit Source: {u_src}</div>"
                                )
                            st.markdown(
                                f"<div class='math-basis-box'><b>Calculation Basis (Columns Used for Math):</b>"
                                f"{''.join(basis_lines)}</div>",
                                unsafe_allow_html=True,
                            )
                        elif math_basis:
                            m_col = html.escape(str(math_basis.get("math_columns_summary") or "—"))
                            a_col = html.escape(str(math_basis.get("activity_columns_summary") or "—"))
                            u_src = html.escape(str(math_basis.get("unit_source_summary") or "—"))
                            st.markdown(
                                f"<div class='math-basis-box'>"
                                f"<div><b>Calculation Basis — Math Column(s) Used:</b> <span class='math-col-code'>{m_col}</span></div>"
                                f"<div style='margin-top:4px;font-size:12.5px;color:#334155;'>"
                                f"<b>Activity / Mode Column(s):</b> <span class='math-col-code'>{a_col}</span> &nbsp;·&nbsp; "
                                f"<b>Unit Detection:</b> {u_src}</div>"
                                f"</div>",
                                unsafe_allow_html=True,
                            )

                        st.write("")
                        m1, m2, m3, m4 = st.columns(4)
                        m1.metric("Calculated Rows", calc_summary["calculated_rows"])
                        m2.metric("Total CO₂e Calculated", f"{calc_summary['total_co2e_kg']:,.2f} kg")
                        m3.metric("Uncalculated Rows", calc_summary["review_rows"])
                        m4.metric("Sent to Gemini", f"{gem_count} / {len(records_out)} rows")

                        # Explain which columns/rows could not be calculated and why
                        uncalc_records = [r for r in records_out if r.get("status") != "calculated"]
                        if uncalc_records:
                            grouped_reasons: dict[tuple[str, str], int] = {}
                            for ur in uncalc_records:
                                u_col = str(ur.get("math_column") or "Unmapped Quantity Column")
                                u_why = str(ur.get("review_reason") or "Missing matching factor or numeric quantity")
                                grouped_reasons[(u_col, u_why)] = grouped_reasons.get((u_col, u_why), 0) + 1
                            bullets = "<br>".join(
                                f"• <b>Column:</b> <code>{html.escape(col)}</code> — {html.escape(why)} ({cnt} row{'s' if cnt > 1 else ''})"
                                for (col, why), cnt in grouped_reasons.items()
                            )
                            st.warning(f"**Why some rows could not be calculated:**\n\n" + "\n".join(
                                f"- **Column `{col}`**: {why} ({cnt} row{'s' if cnt > 1 else ''})"
                                for (col, why), cnt in grouped_reasons.items()
                            ))

                        # Per-Record Calculation Output Table
                        if records_out:
                            hdr_l, hdr_csv, hdr_docx = st.columns([3.2, 1.15, 1.25])
                            with hdr_l:
                                st.markdown("##### Calculation Output Table")
                            df_out_csv = pd.DataFrame([
                                {
                                    "Row #": idx,
                                    "Activity": (
                                        f"{r.get('raw_activity')} -> {r.get('activity_type')}"
                                        if r.get("raw_activity") and r.get("raw_activity") != r.get("activity_type")
                                        else (r.get("activity_type") or "—")
                                    ),
                                    "Math Column Used": r.get("math_column") or "—",
                                    "Unit": r.get("original_unit") or r.get("standard_unit") or "—",
                                    "Unit After Conversion": r.get("standard_unit") or "—",
                                    "Emission Factor Used": r.get("factor_used") or "— (Not Calculated)",
                                    "How It's Calculated": r.get("calculation_formula") or "—",
                                    "Emission Value (kg CO2e)": (
                                        round(float(r["total_co2e_kg"]), 4)
                                        if r.get("total_co2e_kg") is not None
                                        else None
                                    ),
                                    "Sent to Gemini": bool(r.get("sent_to_gemini", False)),
                                }
                                for idx, r in enumerate(records_out, start=1)
                            ])
                            with hdr_csv:
                                st.download_button(
                                    label="Export Output CSV",
                                    data=df_out_csv.to_csv(index=False).encode("utf-8"),
                                    file_name=f"{os.path.splitext(card['filename'])[0]}_calculation_output.csv",
                                    mime="text/csv",
                                    key=f"dl_out_{upload_key}",
                                    on_click=_safe_log_ui_event,
                                    args=(
                                        jwt_token,
                                        "EXPORT_CSV",
                                        "report",
                                        str(batch_id or ""),
                                        f"Exported CSV output table for '{card['filename']}'",
                                    ),
                                    use_container_width=True,
                                )
                            with hdr_docx:
                                docx_bytes = _build_output_docx(
                                    card["filename"],
                                    batch_id,
                                    category,
                                    calc_summary,
                                    df_out_csv,
                                )
                                st.download_button(
                                    label="Export Output DOCX",
                                    data=docx_bytes,
                                    file_name=f"{os.path.splitext(card['filename'])[0]}_calculation_output.docx",
                                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                    key=f"dl_docx_{upload_key}",
                                    on_click=_safe_log_ui_event,
                                    args=(
                                        jwt_token,
                                        "EXPORT_DOCX",
                                        "report",
                                        str(batch_id or ""),
                                        f"Exported Word DOCX output table for '{card['filename']}'",
                                    ),
                                    use_container_width=True,
                                )

                            df_out_ui = pd.DataFrame([
                                {
                                    "Row #": idx,
                                    "Activity": (
                                        f"{r.get('raw_activity')} ({r.get('activity_type')})"
                                        if r.get("raw_activity") and r.get("raw_activity") != r.get("activity_type")
                                        else (r.get("activity_type") or "—")
                                    ),
                                    "Math Column Used": r.get("math_column") or "—",
                                    "Unit": r.get("original_unit") or r.get("standard_unit") or "—",
                                    "Unit After Conversion": r.get("standard_unit") or "—",
                                    "Emission Factor Used": r.get("factor_used") or "— (Not Calculated)",
                                    "How It's Calculated": r.get("calculation_formula") or "—",
                                    "Emission Value (kg CO₂e)": (
                                        f"{float(r['total_co2e_kg']):,.4f} kg"
                                        if r.get("total_co2e_kg") is not None
                                        else "— (Not Calculated)"
                                    ),
                                    "Sent to Gemini": "True" if bool(r.get("sent_to_gemini", False)) else "False",
                                }
                                for idx, r in enumerate(records_out, start=1)
                            ])
                            st.dataframe(df_out_ui, use_container_width=True, hide_index=True)

                        if st.toggle("Show Full Schema Column Mapping", value=False, key=f"colmap_{upload_key}"):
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

    elif page == "Emissions Ledger":
        render_header(
            "Data & Emissions Ledger",
            "Emissions Ledger",
            "Read directly from Calculated Outcomes, resolve uncalculated / Unknown rows, and manage uploaded file batches.",
        )
        outcomes_list = api_list_outcomes(jwt_token)
        review_list = api_list_review_items(jwt_token)
        batches_list = api_list_batches(jwt_token)

        rev_tab_title = f"Needs Review ({len(review_list)})" if review_list else "Needs Review"
        tab_outcomes, tab_review, tab_batches = st.tabs([
            "Calculated Outcomes",
            rev_tab_title,
            "Uploaded Files",
        ])

        with tab_outcomes:
            df_out = pd.DataFrame(outcomes_list)
            with st.container(border=True):
                if df_out.empty:
                    st.info("No outcome rows recorded yet. Upload an activity file in Upload & Classify.")
                else:
                    display_outcomes = pd.DataFrame({
                        "Outcome #": df_out["outcome_id"].apply(lambda x: f"#{x}"),
                        "Batch #": df_out["batch_id"].apply(lambda x: f"#{x}"),
                        "File": df_out["filename"].fillna("—"),
                        "Scope": df_out["scope_category"].apply(
                            lambda c: f"Category {int(c)}" if pd.notna(c) and c is not None else "—"
                        ),
                        "Activity": df_out["activity_type"].astype(str).str.replace("_", " ").str.title(),
                        "Math Column": df_out["math_column"].fillna("—"),
                        "Unit": df_out["original_unit"].fillna("—"),
                        "Unit After Conversion": df_out["standard_unit"].fillna("—"),
                        "Factor Used": df_out["factor_used"].fillna("— (Not Calculated)"),
                        "How It's Calculated": df_out["calculation_formula"].fillna("—"),
                        "Emission Value": df_out["total_co2e_kg"].apply(
                            lambda v: f"{float(v):,.4f} kg" if pd.notna(v) and v is not None else "— (Not Calculated)"
                        ),
                        "Sent to Gemini": df_out["sent_to_gemini"].apply(lambda b: "True" if bool(b) else "False"),
                    })
                    event_e = st.dataframe(
                        display_outcomes,
                        use_container_width=True,
                        hide_index=True,
                        on_select="rerun",
                        selection_mode="single-row",
                        key="tbl_calculated_outcomes",
                    )
                    if event_e.selection.rows:
                        sel_row = df_out.iloc[event_e.selection.rows[0]]
                        if sel_row.get("status") == "calculated":
                            show_activity_details(jwt_token, int(sel_row["activity_id"]))
                        else:
                            st.warning(
                                f"Row #{int(sel_row['activity_id'])} is pending review: "
                                f"{sel_row.get('uncalculated_reason') or sel_row.get('calculation_formula')} "
                                "(Open the 'Needs Review' tab to assign an emission factor.)"
                            )

        with tab_review:
            df_rev = pd.DataFrame(review_list)
            with st.container(border=True):
                if df_rev.empty:
                    st.success("All uploaded rows are calculated — no unmapped or Unknown items pending review.")
                else:
                    st.caption("Select any row below (including files classified as 'Unknown') to assign an official emission factor and calculate CO₂e.")
                    display_rev = pd.DataFrame({
                        "Activity #": df_rev["activity_id"].apply(lambda x: f"#{x}"),
                        "Batch #": df_rev["batch_id"].apply(lambda x: f"#{x}"),
                        "File Name": df_rev["filename"].fillna("—"),
                        "Raw Activity": df_rev["activity_type"].fillna("—"),
                        "Math Column": df_rev["math_column"].fillna("—") if "math_column" in df_rev.columns else "—",
                        "Converted Value": df_rev.apply(
                            lambda r: f"{float(r['standard_value']):,.2f} {r['standard_unit'] or ''}"
                            if pd.notna(r.get("standard_value")) and r.get("standard_value") is not None
                            else "—",
                            axis=1,
                        ),
                        "Reason": df_rev["review_reason"].fillna("—"),
                        "Sent to Gemini": (
                            df_rev["sent_to_gemini"].apply(lambda b: "True" if bool(b) else "False")
                            if "sent_to_gemini" in df_rev.columns
                            else "False"
                        ),
                    })
                    event_r = st.dataframe(
                        display_rev,
                        use_container_width=True,
                        hide_index=True,
                        on_select="rerun",
                        selection_mode="single-row",
                        key="tbl_needs_review",
                    )
                    if event_r.selection.rows:
                        show_review_resolution_dialog(jwt_token, df_rev.iloc[event_r.selection.rows[0]].to_dict())

        with tab_batches:
            df_batches = pd.DataFrame(batches_list)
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
                    event_b = st.dataframe(
                        display_batches,
                        use_container_width=True,
                        hide_index=True,
                        on_select="rerun",
                        selection_mode="single-row",
                        key="tbl_upload_batches",
                    )
                    if event_b.selection.rows:
                        show_batch_details(jwt_token, df_batches.iloc[event_b.selection.rows[0]].to_dict())

    elif page == "User Activity Logs" and is_admin:
        render_header(
            "Governance & Audit",
            "User Activity Logs",
            "Admin-only chronological audit trail of all user actions, uploads, updates, deletions, exports, and failed/denied attempts across the platform.",
        )
        user_logs = api_list_user_logs(jwt_token, limit=500)
        df_ulogs = pd.DataFrame(user_logs)
        if not df_ulogs.empty:
            total_cnt = len(df_ulogs)
            ok_cnt = int((df_ulogs["status"] == "SUCCESS").sum()) if "status" in df_ulogs.columns else total_cnt
            fail_cnt = int((df_ulogs["status"] == "FAILED").sum()) if "status" in df_ulogs.columns else 0
            den_cnt = int((df_ulogs["status"] == "DENIED").sum()) if "status" in df_ulogs.columns else 0
            lc1, lc2, lc3, lc4 = st.columns(4)
            lc1.metric("Total Events", total_cnt)
            lc2.metric("Successful", ok_cnt)
            lc3.metric("Failed / Errors", fail_cnt)
            lc4.metric("Access Denied", den_cnt)
            st.write("")

        with st.container(border=True):
            if df_ulogs.empty:
                st.info("No user activity logs recorded yet.")
            else:
                f_c1, f_c2, f_c3, f_c4 = st.columns([1.4, 1.1, 1.4, 1.0])
                with f_c1:
                    actions_avail = ["All Actions"] + sorted(df_ulogs["action_type"].dropna().unique().tolist())
                    chosen_action = st.selectbox("Action Type", actions_avail, key="filter_user_action")
                with f_c2:
                    statuses_avail = ["All Statuses"] + sorted(
                        df_ulogs["status"].dropna().unique().tolist() if "status" in df_ulogs.columns else ["SUCCESS"]
                    )
                    chosen_status = st.selectbox("Status", statuses_avail, key="filter_user_status")
                with f_c3:
                    users_avail = ["All Users"] + sorted(df_ulogs["user_email"].dropna().unique().tolist())
                    chosen_user = st.selectbox("User", users_avail, key="filter_user_email")

                if chosen_action != "All Actions":
                    df_ulogs = df_ulogs[df_ulogs["action_type"] == chosen_action]
                if chosen_status != "All Statuses" and "status" in df_ulogs.columns:
                    df_ulogs = df_ulogs[df_ulogs["status"] == chosen_status]
                if chosen_user != "All Users":
                    df_ulogs = df_ulogs[df_ulogs["user_email"] == chosen_user]

                def _fmt_target(r):
                    ent = str(r.get("target_entity") or "").strip()
                    tid = str(r.get("target_id") or "").strip()
                    labels = {
                        "user": "User Account",
                        "upload_batch": "Uploaded File",
                        "upload_file": "File",
                        "report": "Report",
                        "emission_factor": "Emission Factor",
                        "activity": "Activity Row",
                        "admin_resource": "Admin Settings",
                    }
                    nice = labels.get(ent, ent.replace("_", " ").title() if ent else "—")
                    if not tid:
                        return nice
                    if ent in ("upload_batch", "report"):
                        return f"{nice} (Batch #{tid})"
                    if ent == "upload_file":
                        return f"{nice}: {tid}"
                    return f"{nice} (#{tid})" if tid.isdigit() else f"{nice} ({tid})"

                display_ulogs = pd.DataFrame({
                    "Log #": df_ulogs["log_id"].apply(lambda x: f"#{x}"),
                    "Timestamp": pd.to_datetime(df_ulogs["created_at"]).dt.strftime("%d %b %Y · %I:%M:%S %p"),
                    "User": df_ulogs["user_email"],
                    "Role": df_ulogs["user_role"].fillna("—").str.title(),
                    "Action": df_ulogs["action_type"],
                    "Status": df_ulogs["status"].fillna("SUCCESS") if "status" in df_ulogs.columns else "SUCCESS",
                    "Source": df_ulogs["source"].fillna("API") if "source" in df_ulogs.columns else "API",
                    "Target": df_ulogs.apply(_fmt_target, axis=1),
                    "Details": df_ulogs["details"].fillna("—"),
                })
                with f_c4:
                    st.write("")
                    st.write("")
                    st.download_button(
                        label="Export Logs CSV",
                        data=display_ulogs.to_csv(index=False).encode("utf-8"),
                        file_name="user_activity_logs.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )
                st.dataframe(display_ulogs, use_container_width=True, hide_index=True)

    elif page == "Emission Factors" and is_admin:
        render_header(
            "Reference Repository",
            "Scope 3 Emission Factors",
            "Official EPA GHG Hub 2025, UK DEFRA 2024 v1.1 & EPA WARM v15.2 conversion factors. Select any row to view source metadata.",
        )
        factors_list = api_list_factors(jwt_token)
        df_fac = pd.DataFrame(factors_list)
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
                    "CO₂e Factor": df_fac["co2e_factor"].apply(lambda v: f"{float(v):.6f} kg"),
                    "Source": df_fac.apply(lambda r: f"{r['source_name']} ({r['version_year']})", axis=1),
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

        if not df_fac.empty:
            st.write("")
            with st.container(border=True):
                st.markdown("##### Update Emission Factor (Administrator)")
                st.caption("Updates are authenticated via Admin JWT Bearer token and logged in Factor Change Logs.")
                with st.form("edit_factor_form"):
                    factor_options = {
                        f"#{r['factor_id']} · {str(r['activity_type']).replace('_', ' ').title()} (Current: {float(r['co2e_factor']):.4f} kg / {r['unit']})": int(r["factor_id"])
                        for _, r in df_fac.iterrows()
                    }
                    c_f1, c_f2 = st.columns([2, 1])
                    with c_f1:
                        selected_label = st.selectbox("Select Factor", list(factor_options.keys()))
                        selected_fid = factor_options[selected_label]
                        selected_cur_val = float(df_fac.loc[df_fac["factor_id"] == selected_fid, "co2e_factor"].iloc[0])
                    with c_f2:
                        new_val = st.number_input("New CO₂e Factor (kg/unit)", min_value=0.0, value=selected_cur_val, format="%.6f")
                    reason = st.text_input("Reason for Change", placeholder="e.g. Updated to EPA 2025 Hub revision")
                    if st.form_submit_button("Update Factor", type="primary"):
                        try:
                            upd_resp = api_update_factor(jwt_token, factor_options[selected_label], new_val, reason)
                            recalc_n = int(upd_resp.get("recalculated_rows", 0))
                            st.success(
                                f"Emission factor updated and {recalc_n} historical row(s) recalculated automatically."
                            )
                            st.rerun()
                        except APIPermissionError as err:
                            st.error(str(err))
                        except APIRequestError as err:
                            st.error(str(err))

    elif page == "Factor Change Logs" and is_admin:
        render_header(
            "Governance & Audit",
            "Emission Factor Change Logs",
            "Audit trail of administrator updates to Scope 3 emission factors and automatic historical recalculations.",
        )
        logs_list = api_list_factor_logs(jwt_token)
        df_logs = pd.DataFrame(logs_list)
        with st.container(border=True):
            if df_logs.empty:
                st.info("No emission factor changes have been logged yet.")
            else:
                display_logs = pd.DataFrame({
                    "Log #": df_logs["log_id"].apply(lambda x: f"#{x}"),
                    "Factor #": df_logs["factor_id"].apply(lambda x: f"#{x}"),
                    "Activity Type": df_logs["activity_type"].astype(str).str.replace("_", " ").str.title(),
                    "Previous Value": df_logs["old_factor"].apply(lambda v: f"{float(v):.6f} kg"),
                    "Updated Value": df_logs["new_factor"].apply(lambda v: f"{float(v):.6f} kg"),
                    "Recalculated Rows": (
                        df_logs["recalculated_rows"].fillna(0).astype(int)
                        if "recalculated_rows" in df_logs.columns
                        else 0
                    ),
                    "Updated By": df_logs["changed_by"],
                    "Justification": df_logs["reason"].fillna("—"),
                    "Updated On": pd.to_datetime(df_logs["changed_at"]).dt.strftime("%d %b %Y · %I:%M %p"),
                })
                st.dataframe(display_logs, use_container_width=True, hide_index=True)

except JWTAuthError as auth_err:
    _invalidate_jwt_and_redirect(str(auth_err))
except APIPermissionError as perm_err:
    st.error(f"Access Denied: {perm_err}")
except APIRequestError as req_err:
    st.error(f"Request Error: {req_err}")
except Exception:
    err_ref = make_error_ref()
    _ui_log.exception("Unhandled Streamlit UI error [%s]", err_ref)
    st.error(f"Something went wrong while loading this view (Ref: {err_ref}). Please refresh or try again.")
