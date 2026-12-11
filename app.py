
import streamlit as st

import screens
from database import create_tables

# Configure the webpage
st.set_page_config(page_title="AI College Entrance System", layout="wide")
create_tables()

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

# Login page: nothing below runs until the password is correct
if not st.session_state.get("logged_in"):
    left, middle, right = st.columns([1, 1.2, 1])
    with middle.form("login_form"):
        st.subheader("Admin login")
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Log in", type="primary"):
            if (username == "admin"
                    and password == st.secrets["admin_password"]):
                st.session_state.logged_in = True
                st.rerun()
            else:
                st.error("Wrong username or password.")
    st.stop()

st.sidebar.button("Log out", on_click=st.session_state.clear)

# Sidebar navigation
st.sidebar.header("CAMPUS\n\nENTRY SYSTEM")
for name in PAGES:
    st.sidebar.button(
        name, on_click=open_page, args=(name,), use_container_width=True,
        type="primary" if st.session_state.page == name else "secondary")

# Smooth movement: each tab fades and slides in, menu buttons ease on hover
number = list(PAGES).index(st.session_state.page)
st.html(f"""
<style>
@keyframes page{number} {{
    from {{opacity: 0; transform: translateY(12px);}}
    to {{opacity: 1; transform: translateY(0);}}
}}
[data-testid="stMainBlockContainer"] {{animation: page{number} .4s ease-out;}}
section[data-testid="stSidebar"] button {{
    transition: background-color .25s ease, transform .2s ease;
}}
section[data-testid="stSidebar"] button:hover {{transform: translateX(4px);}}
</style>
""")

PAGES[st.session_state.page]()
