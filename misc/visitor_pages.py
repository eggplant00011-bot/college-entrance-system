import html
from datetime import date

import pandas as pd
import streamlit as st

from misc import auth
from misc.database import add_entry, connect_db, now, run, today


def register_visitor(name, contact, host, purpose, visit, reference):
    """Save a visitor and open a review case. Returns the visitor number.""" 
    connection = connect_db()
    with connection:
        visitor_id = connection.execute(
            "INSERT INTO visitors (name, purpose, person_to_meet, visit_date, "
            "contact, id_reference) VALUES (?,?,?,?,?,?)",
            (name, purpose, host, str(visit), contact, reference)).lastrowid
    connection.close()
    number = f"VIS-{visitor_id:04d}"
    add_entry("Visitor", number, name, "Visitor registration", "Pending",
              reason="Visitor awaiting approval",
              when=f"{visit} {now()[11:]}")
    return number


def find_visitor(number, contact):
    """Both the visitor number and the contact number must match."""
    digits = number.strip().upper().replace("VIS-", "")
    if not digits.isdecimal() or len(digits) > 9 or not contact.strip():
        return None
    rows = run("SELECT visitor_id, name, person_to_meet, visit_date, status, "
               "check_out FROM visitors WHERE visitor_id = ? AND contact = ?",
               (int(digits), contact.strip()))
    return rows[0] if rows else None


def visitor_pass(visitor_id, name, host, visit):
    """A small printable pass for an approved visitor."""
    return ("<!doctype html><meta charset='utf-8'><title>Visitor pass</title>"
            "<div style='font-family:Arial;max-width:320px;margin:40px auto;"
            "border:2px solid #000;border-radius:16px;padding:24px;"
            "text-align:center'><h2>Campus visitor pass</h2>"
            f"<h1>VIS-{visitor_id:04d}</h1><p><b>{html.escape(name)}</b></p>"
            f"<p>To meet: {html.escape(host)}</p>"
            f"<p>Valid on: {html.escape(visit)}</p></div>")


def check_in(visitor_id):
    when = now()
    run("UPDATE visitors SET check_in = ? WHERE visitor_id = ?",
        (when, visitor_id))
    run("UPDATE entry_records SET entry_time = ? WHERE person_id = ?",
        (when, f"VIS-{visitor_id:04d}"))


def check_out(visitor_id):
    when = now()
    run("UPDATE visitors SET check_out = ? WHERE visitor_id = ?",
        (when, visitor_id))
    run("UPDATE entry_records SET exit_time = ? WHERE person_id = ?",
        (when, f"VIS-{visitor_id:04d}"))


def registration_tab():
    with st.form("visitor_form"):
        first, second = st.columns(2)
        name = first.text_input("Full name").strip()
        contact = second.text_input("Contact number").strip()
        host = first.text_input("Person to meet (staff or department)").strip()
        purpose = second.text_input("Purpose of visit").strip()
        visit = first.date_input("Visit date", min_value=date.today(),
                                 format="DD/MM/YYYY")
        reference = second.text_input("Visitor ID reference (optional)")
        if st.form_submit_button("Save registration", type="primary"):
            if not all([name, contact, host, purpose]):
                st.error("Fill in name, contact, person to meet and purpose.")
            elif not (contact.isdecimal() and len(contact) == 10):
                st.error("Enter a 10-digit contact number.")
            else:
                number = register_visitor(name, contact, host, purpose,
                                          visit, reference.strip())
                st.success(f"Registered. Your visitor number is **{number}**. "
                           "Note it down to check your approval and get "
                           "your pass.")


def status_tab():
    number = st.text_input("Visitor number (for example VIS-0001)")
    contact = st.text_input("Contact number used to register")
    if not (number and contact):
        return
    found = find_visitor(number, contact)
    if not found:
        st.error("No visitor matches those details.")
        return
    visitor_id, name, host, visit, status, left = found
    if left:
        st.info("This visit is complete.")
    elif status == "Pending":
        st.warning("Waiting for staff approval.")
    elif status != "Approved":
        st.error("This visit was not approved.")
    elif visit < today():
        st.info("This pass has expired.")
    else:
        st.success(f"Approved for {visit}.")
        st.download_button("Download pass",
                           visitor_pass(visitor_id, name, host, visit),
                           f"pass_VIS-{visitor_id:04d}.html", "text/html")


def desk_tab():
    """Staff only: approved visitors to check in and out."""
    rows = run("SELECT visitor_id, name, person_to_meet, check_in FROM visitors "
               "WHERE status = 'Approved' AND check_out IS NULL "
               "AND (visit_date = ? OR check_in IS NOT NULL) "
               "ORDER BY visitor_id", (today(),))
    if not rows:
        st.caption("No approved visitors to check in or out today.")
    for visitor_id, name, host, arrived in rows:
        left, right = st.columns([4, 1], vertical_alignment="center")
        left.text(f"VIS-{visitor_id:04d}  {name}, to meet {host}"
                  + (f" (inside since {arrived[11:16]})" if arrived else ""))
        right.button("Check out" if arrived else "Check in",
                     key=f"desk_{visitor_id}",
                     on_click=check_out if arrived else check_in,
                     args=(visitor_id,))

    st.subheader("All visitors")
    everyone = run("SELECT visitor_id, name, contact, person_to_meet, purpose, "
                   "visit_date, status, check_in, check_out FROM visitors "
                   "ORDER BY visitor_id DESC")
    data = pd.DataFrame(everyone, columns=[
        "No.", "Name", "Contact", "To meet", "Purpose", "Visit date",
        "Status", "Checked in", "Checked out"])
    st.dataframe(data, hide_index=True, use_container_width=True)


def visitors():
    st.title("Visitors")
    st.caption("Register a visit, check approval and get a pass")
    names = ["Register", "My pass"]
    if auth.is_admin():
        names.append("Visitor desk")
    tabs = st.tabs(names)
    with tabs[0]:
        registration_tab()
    with tabs[1]:
        status_tab()
    if auth.is_admin():
        with tabs[2]:
            desk_tab()
