import streamlit as st                    # streamlit for the web UI
import pandas as pd                      # pandas to read CSV and Excel files
from docx import Document                # python-docx to read Word (.docx) files
from app.config import MAX_FILE_SIZE_MB, MAX_FILE_SIZE_BYTES
from app.services.classifier_service import classify_dataset
from app.services.auth_service import register_user, authenticate_user


# ── helper to extract tables (or paragraphs) from a Word (.docx) file ──
def read_docx(file):
    doc = Document(file)

    # 1. If the Word doc has tables, combine them into a DataFrame
    if doc.tables:
        all_rows = []
        headers = None

        for table in doc.tables:
            for i, row in enumerate(table.rows):
                cells = [cell.text.strip() for cell in row.cells]
                if i == 0 and headers is None:
                    headers = cells               # use first row of first table as column headers
                elif cells != headers:            # skip repeated header rows in extra tables
                    all_rows.append(cells)

        if headers and all_rows:
            return pd.DataFrame(all_rows, columns=headers)

    # 2. Fallback: if there are no tables, read non-empty paragraphs as text rows
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    if paragraphs:
        return pd.DataFrame({"document_text": paragraphs})

    return pd.DataFrame()                         # empty document


# ── safely load an uploaded file into a dataframe ──
def load_file(file):

    if file.size == 0:                               # file is completely empty
        st.warning(f"'{file.name}' is empty. Skipping.")
        return None

    if file.size > MAX_FILE_SIZE_BYTES:              # file is too large
        mb = file.size / (1024 * 1024)
        st.error(f"'{file.name}' is {mb:.1f} MB — exceeds the {MAX_FILE_SIZE_MB} MB limit.")
        return None

    try:
        if file.name.endswith(".csv"):
            df = pd.read_csv(file)                   # read CSV

        elif file.name.endswith((".xlsx", ".xls")):
            df = pd.read_excel(file)                 # read Excel

        elif file.name.endswith(".docx"):
            df = read_docx(file)                     # read Word document

        else:
            st.error(f"'{file.name}' is not a supported file type.")
            return None

    except Exception as e:
        st.error(f"Could not read '{file.name}'. It may be corrupted. Error: {e}")
        return None

    if df.empty:                                     # file read fine but has no rows
        st.warning(f"'{file.name}' contains no data. Skipping.")
        return None

    if len(df.columns) == 0:                         # file has no columns at all
        st.warning(f"'{file.name}' has no columns. Skipping.")
        return None

    return df                                        # all good — return the dataframe


# ── login & sign up UI ──
def show_auth_page():
    st.title("Carbon Tracker - Login / Sign Up")
    login_tab, signup_tab = st.tabs(["Login", "Sign Up"])

    with login_tab:
        with st.form("login_form"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Login")
            if submitted:
                ok, result = authenticate_user(email, password)
                if ok:
                    st.session_state["user"] = result
                    st.rerun()
                else:
                    st.error(result)

    with signup_tab:
        with st.form("signup_form"):
            full_name = st.text_input("Full Name")
            email = st.text_input("Email")
            department = st.text_input("Department (optional, e.g. IT, Ops, HR)")
            password = st.text_input("Password", type="password")
            confirm_pw = st.text_input("Confirm Password", type="password")
            submitted = st.form_submit_button("Create Account")
            if submitted:
                if password != confirm_pw:
                    st.error("Passwords do not match.")
                else:
                    ok, result = register_user(full_name, email, password, department)
                    if ok:
                        st.session_state["user"] = result
                        st.success("Account created! Logging you in...")
                        st.rerun()
                    else:
                        st.error(result)


# ── main app ──

if "user" not in st.session_state:
    show_auth_page()
    st.stop()

user = st.session_state["user"]
with st.sidebar:
    st.write(f"Signed in as **{user['full_name']}**")
    if user.get("department"):
        st.caption(f"Department: {user['department']}")
    if st.button("Logout"):
        del st.session_state["user"]
        st.rerun()

st.title("Carbon Tracker - File Upload & AI Classifier")

st.write("Upload your CSV, Excel, or Word files. The AI will classify each file as Travel, Commute, or Waste.")
st.caption(f"Max file size: {MAX_FILE_SIZE_MB} MB. Accepted: CSV, XLSX, XLS, DOCX.")

# the upload widget
uploaded_files = st.file_uploader(
    label="Choose files",
    type=["csv", "xlsx", "xls", "docx"],
    accept_multiple_files=True
)

if uploaded_files:

    for file in uploaded_files:

        st.subheader(f" {file.name}")
        st.caption(f"Size: {file.size / 1024:.1f} KB")

        # step 1: load the file into a dataframe
        df = load_file(file)

        if df is not None:

            # step 2: show basic file info
            st.write(f"**Rows:** {df.shape[0]}  |  **Columns:** {df.shape[1]}")
            st.dataframe(df.head(10))    # show first 10 rows as a table

            # step 3: send the dataframe to our AI classifier
            st.write("Classifying...")

            with st.spinner("Classifying..."):      # show a loading spinner while AI thinks
                try:
                    result   = classify_dataset(df)      # returns {"categories": "...", "reason": "..."}
                    category = result["categories"]
                    reason   = result["reason"]
                except Exception as e:
                    category = "Unknown"
                    reason   = ""
                    st.error(f"AI classification failed: {e}")

            # step 4: show the result — handles single or multiple categories
            category_map = {
                "Travel"  : "✈️  Category 6 — Business Travel",
                "Commute" : "🚗  Category 7 — Employee Commuting",
                "Waste"   : "🗑️  Category 5 — Waste Generated in Operations",
            }

            # split in case AI returned multiple e.g. "Travel, Waste"
            detected = [c.strip() for c in category.split(",")]

            if category == "Unknown" or not detected:
                st.warning("❓ AI could not confidently classify this file.")
                if reason:
                    st.caption(f"💬 Reason: {reason}")

            else:
                for cat in detected:
                    if cat in category_map:
                        st.success(f"AI detected: **{cat}** — {category_map[cat]}")

                # show the AI's reasoning below the result
                st.caption(f"💬 Reason: {reason}")

                # if more than one category found, show a note explaining why
                if len(detected) > 1:
                    st.info("ℹ️ This file contains mixed data from multiple categories.")

        st.divider()    # draw a horizontal line between files

else:
    st.info("No files uploaded yet. Please upload a CSV or Excel file.")
