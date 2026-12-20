import os
import time

# Use Indian Standard Time (UTC+5:30) for every timestamp, wherever it runs
os.environ["TZ"] = "IST-5:30"
if hasattr(time, "tzset"):
    time.tzset()
import streamlit as st

import screens
from database import create_tables, purge_old_captures

# Configure the webpage
st.set_page_config(page_title="AI College Entrance System", layout="wide")

create_tables()


# Delete snapshots older than the retention period (checked at most hourly)
@st.cache_data(ttl=3600)
def clean_old_snapshots():
    return purge_old_captures()


clean_old_snapshots()


# Styling to match the blueprint
st.markdown("""
<style>
section[data-testid="stSidebar"] {background:#172a4a;}
section[data-testid="stSidebar"] h2, section[data-testid="stSidebar"] p {color:#dbe4f3;}
section[data-testid="stSidebar"] button {background:transparent; border:0;
    justify-content:flex-start;}
section[data-testid="stSidebar"] button[kind="primary"],
section[data-testid="stSidebar"] button[data-testid="stBaseButton-primary"] {background:#264a7a;}
div[data-testid="stVerticalBlockBorderWrapper"], div[data-testid="stForm"] {
    background:#fff; border-radius:12px;}
.card {background:#fff; border:1px solid #dde4ee; border-left:6px solid;
    border-radius:10px; padding:12px 16px; margin-bottom:8px;}
.card b {display:block; font-size:2rem;}
.card span {color:#64748b; font-size:.85rem;}
.admin {float:right; background:#e5efff; color:#2563eb; font-weight:700;
    padding:8px 20px; border-radius:8px;}
</style>
""", unsafe_allow_html=True)

PAGES = {
    "Overview": screens.overview,
    "Live Verification": screens.live_verification,
    "Visitors": screens.visitors,
    "Manual Review": screens.manual_review,
    "Entry Records & Reports": screens.entry_records,
    "Settings": screens.settings,
}

if "page" not in st.session_state:
    st.session_state.page = "Overview"


def open_page(name):
    st.session_state.page = name


# Sidebar navigation
st.sidebar.header("CAMPUS\n\nENTRY SYSTEM")
for name in PAGES:
    st.sidebar.button(
        name, on_click=open_page, args=(name,), use_container_width=True,
        type="primary" if st.session_state.page == name else "secondary")

PAGES[st.session_state.page]()
