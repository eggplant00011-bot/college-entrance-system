import html
from datetime import date

import pandas as pd
import streamlit as st

from database import (add_entry, find_person, load_sample_data, now,
                      remove_sample_data, run, today)

DEPARTMENTS = ["BCA", "BBA", "BCom", "BA", "BSc", "Other"]


def header(title, subtitle):
    st.markdown('<span class="admin">ADMIN</span>', unsafe_allow_html=True)
    st.title(title)
    st.caption(subtitle)


def count(condition):
    return run("SELECT COUNT(*) FROM entry_records "
               f"WHERE entry_time LIKE ? AND {condition}", (today() + "%",))[0][0]


def table(rows, columns):
    return pd.DataFrame(rows, columns=columns)


# Screen 1
def overview():
    header("Admin Dashboard",
           "Live campus entrance activity and verification summary")
    verified = count("entry_status = 'Verified'")
    pending = count("entry_status = 'Pending'")
    visitors = count("person_type = 'Visitor'")
    cards = [
        ("Today's Entries", count("1"), "Registered entries", "#2563eb"),
        ("Verified", verified, "Face + college ID", "#16a34a"),
        ("Pending Review", pending, "Requires staff decision", "#d97706"),
        ("Visitors", visitors, "Registered today", "#0f766e"),
    ]
    for column, (label, value, note, colour) in zip(st.columns(4), cards):
        column.markdown(
            f'<div class="card" style="border-left-color:{colour}">{label}'
            f'<b>{value}</b><span>{note}</span></div>', unsafe_allow_html=True)

    left, right = st.columns([3, 2])
    with left.container(border=True):
        st.subheader("Entry activity")
        rows = run("SELECT substr(entry_time, 12, 2), COUNT(*) FROM entry_records "
                   "WHERE entry_time LIKE ? GROUP BY 1 ORDER BY 1", (today() + "%",))
        if rows:
            st.bar_chart(table(rows, ["Hour", "Entries"]), x="Hour",
                         y="Entries", color="#2563eb")
        else:
            st.info("No entries yet today. Verify a person, or load sample "
                    "data from Settings.")
    with right:
        total = max(count("1"), 1)
        with st.container(border=True):
            st.subheader("Verification status")
            for label, value in [("Verified", verified), ("Pending", pending),
                                 ("Visitor", visitors)]:
                st.progress(min(value / total, 1.0), text=f"{label}: {value}")
        with st.container(border=True):
            st.subheader("Recent alerts")
            alerts = run("SELECT reason FROM verification_records WHERE "
                         "review_status = 'Pending' ORDER BY verification_id "
                         "DESC LIMIT 3")
            for (reason,) in alerts:
                st.write("🟠", reason)
            if not alerts:
                st.write("🟢 No cases waiting for review")


def evidence_table():
    run("CREATE TABLE IF NOT EXISTS review_evidence "
        "(verification_id INTEGER PRIMARY KEY, photo BLOB, details TEXT)")


# Screens 2 and 3
def live_verification():
    header("Live Verification",
           "Integrated face recognition and college ID verification")
    st.info("Prototype: the recognition models are not connected yet. "
            "The operator confirms the face and uniform checks.")
    face_tab, uniform_tab = st.tabs(["Face + College ID", "Uniform Verification"])

    with face_tab:
        left, right = st.columns(2)
        with left.container(border=True):
            st.subheader("Camera input")
            photo = st.camera_input("Capture the person at the entrance")
        with right.form("verify_form", clear_on_submit=True):
            st.subheader("Identity verification")
            college_id = st.text_input("College ID").strip()
            face = st.selectbox("Face match (checked by operator)",
                                ["Uncertain", "Matched", "Not matched"])
            if st.form_submit_button("Verify entry", type="primary"):
                if not college_id or not photo:
                    st.error("Take a photo and enter a college ID.")
                else:
                    person = find_person(college_id)
                    passed = bool(person) and face == "Matched"
                    if not person:
                        reason = "College ID not registered"
                    elif face == "Not matched":
                        reason = "Face does not match"
                    elif face == "Uncertain":
                        reason = "Operator unsure about face"
                    else:
                        reason = ""
                    person_type, person_id, name = (
                        person[:3] if person else
                        ("Unknown", college_id, "Unknown case"))
                    add_entry(person_type, person_id, name,
                              "Face + ID match" if passed else "Manual review",
                              "Verified" if passed else "Pending", face,
                              "Matched" if person else "Not found", reason)
                    details = (f"ID typed: {college_id} | "
                               f"Registered to: {name if person else 'nobody'} | "
                               f"Face: {face}")
                    evidence_table()
                    run("INSERT OR REPLACE INTO review_evidence VALUES "
                        "((SELECT MAX(verification_id) FROM verification_records),"
                        "?,?)", (photo.getvalue(), details))
                    if passed:
                        st.success(f"MATCH: {name}, {person[3]}")
                    else:
                        st.warning(f"Sent to manual review: {reason}")

    with uniform_tab:
        st.warning("Supporting check only. Unclear results go to staff review.")
        with st.form("uniform_form", clear_on_submit=True):
            college_id = st.text_input("College ID of a student verified today")
            result = st.radio("Uniform detected", ["Yes", "Unclear", "No"],
                              horizontal=True)
            if st.form_submit_button("Save uniform check"):
                person = find_person(college_id.strip())
                rows = []
                if person and person[0] == "Student":
                    rows = run(
                        "SELECT entry_id, verification_id FROM entry_records "
                        "WHERE person_id = ? AND person_type = 'Student' AND "
                        "entry_time LIKE ? ORDER BY entry_id DESC LIMIT 1",
                        (person[1], today() + "%"))
                if not rows:
                    st.error("Verify this student's face and ID first.")
                else:
                    entry_id, verification_id = rows[0]
                    run("UPDATE verification_records SET uniform_status = ? "
                        "WHERE verification_id = ?", (result, verification_id))
                    if result != "Yes":
                        run("UPDATE verification_records SET review_status = "
                            "'Pending', reason = ? WHERE verification_id = ?",
                            (f"Uniform check: {result}", verification_id))
                        run("UPDATE entry_records SET entry_status = 'Pending' "
                            "WHERE entry_id = ?", (entry_id,))
                    st.success("Uniform check saved.")


# Screen 4
def visitors():
    header("Visitor Registration", "Register visitors and record visit purpose")
    left, right = st.columns([3, 2])
    with left.form("visitor_form"):
        st.subheader("Visitor details")
        first, second = st.columns(2)
        name = first.text_input("Full name")
        contact = second.text_input("Contact number")
        host = first.text_input("Person to meet (staff or department)")
        purpose = second.text_input("Purpose of visit")
        visit = first.date_input("Visit date", min_value=date.today(),
                                 format="DD/MM/YYYY")
        reference = second.text_input("Visitor ID reference (optional)")
        saved = st.form_submit_button("Save registration", type="primary")
        if saved:
            if not all([name.strip(), contact.strip(), host.strip(), purpose.strip()]):
                st.error("Fill in name, contact, person to meet and purpose.")
            else:
                run("INSERT INTO visitors (name, purpose, person_to_meet, "
                    "visit_date, contact, id_reference) VALUES (?,?,?,?,?,?)",
                    (name, purpose, host, str(visit), contact, reference))
                visitor_id = run("SELECT MAX(visitor_id) FROM visitors")[0][0]
                add_entry("Visitor", f"VIS-{visitor_id:04d}", name,
                          "Visitor registration", "Pending",
                          reason="Visitor awaiting approval",
                          when=f"{visit} {now()[11:]}")
                st.success("Registration saved. Approve it in Manual Review.")
    with right.container(border=True):
        st.subheader("Visitor pass preview")
        st.markdown(
            '<div class="card" style="border-left-color:#2563eb">CAMPUS VISITOR'
            f'<p>Visitor: {html.escape(name or "Sample Name")}<br>'
            f'Host: {html.escape(host or "Admin Office")}</p>'
            '<span>Status: Awaiting approval</span></div>',
            unsafe_allow_html=True)
        st.caption("Approval is required before entry.")


def decide(verification_id, person_id, decision):
    reviewer = st.session_state.get("reviewer", "").strip() or "Admin"
    run("UPDATE verification_records SET review_status = ?, reviewer = ? "
        "WHERE verification_id = ?", (decision, reviewer, verification_id))
    run("UPDATE entry_records SET entry_status = ? WHERE verification_id = ?",
        (decision, verification_id))
    if person_id.startswith("VIS-"):
        run("UPDATE visitors SET status = ? WHERE visitor_id = ?",
            (decision, int(person_id[4:])))


# Screen 5
def manual_review():
    header("Manual Review",
           "Authorised staff review uncertain and unrecognised cases")
    cases = run("SELECT verification_id, person_id, person_type, reason, "
                "verification_date FROM verification_records "
                "WHERE review_status = 'Pending' ORDER BY verification_id DESC")
    if not cases:
        st.success("The review queue is empty.")
        return
    evidence_table()
    left, right = st.columns(2)
    with left.container(border=True, height=460):
        st.subheader("Review queue")
        chosen = st.radio("Open cases", cases, label_visibility="collapsed",
                          format_func=lambda c: f"Case #MR-{c[0]:03d}: {c[3]}")
    verification_id, person_id, person_type, reason, when = chosen
    with right.container(border=True):
        st.subheader("Case details")
        st.write(f"**MR-{verification_id:03d}** | :red[{reason}]")
        st.write(f"Type: {person_type}")
        st.write(f"ID reference: {person_id}")
        st.write(f"Recorded: {when}")
        saved = run("SELECT photo, details FROM review_evidence "
                    "WHERE verification_id = ?", (verification_id,))
        if saved:
            st.image(saved[0][0], caption=saved[0][1])
        elif person_id.startswith("VIS-"):
            visit = run("SELECT name, purpose, person_to_meet FROM visitors "
                        "WHERE visitor_id = ?", (int(person_id[4:]),))
            if visit:
                st.info("Visitor: {} | Purpose: {} | To meet: {}".format(*visit[0]))
        else:
            st.info("No photo was saved for this case.")
        st.caption("Approve only after checking the person and their ID. "
                   "Reject if you can't confirm who they are.")
        st.text_input("Reviewer name", key="reviewer")
        approve, reject = st.columns(2)
        approve.button("Approve", on_click=decide, use_container_width=True,
                       args=(verification_id, person_id, "Approved"))
        reject.button("Reject", on_click=decide, use_container_width=True,
                      args=(verification_id, person_id, "Rejected"))

def entry_log():
    rows = run("SELECT entry_time, name, person_id, method, entry_status "
               "FROM entry_records ORDER BY entry_time DESC")
    return table(rows, ["Time", "Person / Visitor", "ID Reference",
                        "Verification", "Decision"])
  

# Screen 6
def entry_records():
    header("Entry Records & Reports",
           "Searchable digital logs and administrative summaries")
    with st.container(border=True):
        st.subheader("Entry log")
        data = entry_log()
        search = st.text_input("Search name / ID / date")
        if search:
            matches = data.astype(str).apply(
                lambda column: column.str.contains(search, case=False, regex=False))
            data = data[matches.any(axis=1)]
        st.dataframe(data, hide_index=True, use_container_width=True)
        st.download_button("Export", data.to_csv(index=False),
                           "entry_log.csv", "text/csv", type="primary")

    data = entry_log()
    st.subheader("Summary of all records")
    left, right = st.columns(2)
    left.dataframe(data["Decision"].value_counts(), use_container_width=True)
    right.dataframe(data["Verification"].value_counts(), use_container_width=True)

def settings():
    header("Settings", "Register people and manage sample data")
    student_tab, staff_tab, data_tab = st.tabs(
        ["Student Registration", "Staff Registration", "Sample Data"])
    with student_tab:
        register("students", "student_id", "Student ID", "year", "Year",
                 ["1st Year", "2nd Year", "3rd Year"])
    with staff_tab:
        register("staff", "staff_id", "Staff ID", "designation", "Designation",
                 ["Lecturer", "Professor", "Office Staff", "Other"])
    with data_tab:
        st.write("Fill the dashboard with the figures shown in the blueprint. "
                 "These rows are marked DEMO and can be removed.")
        if st.button("Load sample data"):
            load_sample_data()
            st.success("Sample data loaded.")
        if st.button("Remove sample data"):
            remove_sample_data()
            st.success("Sample data removed.")


def register(table_name, key, key_label, extra, extra_label, options):
    with st.form(f"{table_name}_form"):
        person_id = st.text_input(key_label).strip()
        name = st.text_input("Name").strip()
        department = st.selectbox("Department", DEPARTMENTS)
        choice = st.selectbox(extra_label, options)
        college_id = st.text_input("College ID").strip()
        if st.form_submit_button("Register"):
            if not person_id or not name or not college_id:
                st.error("Please fill all required fields.")
            elif find_person(college_id):
                st.error("College ID already exists.")
            else:
                try:
                    run(f"INSERT INTO {table_name} ({key}, name, department, "
                        f"{extra}, college_id) VALUES (?,?,?,?,?)",
                        (person_id, name, department, choice, college_id))
                    st.success("Registered successfully!")
                except Exception as error:
                    st.error(f"Could not register: {error}")
