import hmac
import time

import streamlit as st

# Pages anyone can open without the admin password
PUBLIC_PAGES = {"Live Verification", "Visitors"}


def admin_password():
    """The password from the app's secrets, or '' if none is set."""
    try:
        return str(st.secrets["admin"]["password"])
    except Exception:
        return ""


def is_admin():
    return st.session_state.get("is_admin", False)


def logout():
    st.session_state.is_admin = False


def login_form():
    st.title("Staff login")
    password = admin_password()
    if not password:
        # fail closed: without a password the admin pages stay locked
        st.error("No admin password is set. Add an [admin] section with a "
                 "password in the app's Secrets settings.")
        return
    with st.form("login_form"):
        entered = st.text_input("Admin password", type="password")
        if st.form_submit_button("Log in", type="primary"):
            if hmac.compare_digest(entered.encode(), password.encode()):
                st.session_state.is_admin = True
                st.rerun()
            time.sleep(2)  # slow down guessing
            st.error("Wrong password.")
