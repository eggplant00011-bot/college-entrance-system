import html
import os
from datetime import date

import cv2
import numpy as np
import pandas as pd
import streamlit as st
from streamlit_webrtc import WebRtcMode, webrtc_streamer

import uniform_check
from auto_camera import CameraProcessor
from database import (RETENTION_DAYS, add_entry, clear_faces, face_count,
                      find_person, load_sample_data, now, purge_old_captures,
                      remove_sample_data, run, save_face, today)
from face_engine import FaceEngine

DEPARTMENTS = ["BCA", "BBA", "BCom", "BA", "BSc", "Other"]


def header(title, subtitle):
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
    tiles = [("Today's entries", count("1"), "All records", "#e8e8ed"),
             ("Verified", verified, "Face and college ID", "#e6f4ea"),
             ("Waiting for review", pending, "Needs a staff decision", "#fef0d6"),
             ("Visitors", visitors, "Registered today", "#d3e3fd")]
    st.markdown('<div class="tiles">' + "".join(
        f'<div class="tile" style="background:{colour}">{label}<b>{value}</b>'
        f'<small>{note}</small></div>'
        for label, value, note, colour in tiles) + '</div>',
        unsafe_allow_html=True)

    with st.container(key="card_status"):
        st.subheader("Verification status")
        parts = [("Verified", verified, "#1e8e3e"), ("Pending", pending, "#f9ab00"),
                 ("Improper", count("entry_status = 'Improper'"), "#d93025"),
                 ("Visitor", visitors, "#1a73e8")]
        total = max(sum(p[1] for p in parts), 1)
        st.markdown('<div class="split">' + "".join(
            f'<span style="width:{v / total:.1%};background:{c}"></span>'
            for _, v, c in parts if v) + '</div>' + " &nbsp; ".join(
            f'<span style="color:{c}">●</span> {n}' for n, v, c in parts),
            unsafe_allow_html=True)

    left, right = st.columns([2, 1])
    with left.container(key="card_activity"):
        st.subheader("Entries by hour")
        rows = run("SELECT substr(entry_time, 12, 2), COUNT(*) FROM entry_records "
                   "WHERE entry_time LIKE ? GROUP BY 1 ORDER BY 1", (today() + "%",))
        if rows:
            st.bar_chart(table(rows, ["Hour", "Entries"]), x="Hour",
                         y="Entries", color="#424245")
        else:
            st.info("No entries yet today. Start the camera, or load sample "
                    "data from Settings.")
    with right.container(key="card_alerts"):
        st.subheader("Recent alerts")
        alerts = run(
            "SELECT v.reason, e.name, substr(e.entry_time, 12, 5) "
            "FROM verification_records v LEFT JOIN entry_records e "
            "ON e.verification_id = v.verification_id "
            "WHERE v.review_status = 'Pending' "
            "ORDER BY v.verification_id DESC LIMIT 5")
        if alerts:
            st.markdown("".join(
                f'<div class="alert"><div><b>{html.escape(str(reason))}</b>'
                f'<small>{html.escape(str(name or "Unknown person"))} · '
                f'{when or ""}</small></div>'
                '<div><span class="chip Pending">Review</span></div></div>'
                for reason, name, when in alerts), unsafe_allow_html=True)
        else:
            st.caption("No cases waiting for review.")


@st.cache_resource
def get_engine():
    return FaceEngine()


def rtc_config():
    servers = [{"urls": ["stun:stun.l.google.com:19302"]}]
    try:
        servers.append(dict(st.secrets["turn"]))
    except Exception:
        pass  # no TURN configured
    return {"iceServers": servers}

RTC_CONFIG = rtc_config()


@st.fragment(run_every=3)
def auto_activity():
    st.subheader("Live activity")
    rows = run("SELECT e.entry_time, e.name, e.entry_status, "
               "COALESCE(v.reason, '') FROM entry_records e "
               "LEFT JOIN verification_records v "
               "ON v.verification_id = e.verification_id "
               "WHERE e.method LIKE 'Auto%' ORDER BY e.entry_id DESC LIMIT 10")
    waiting = run("SELECT COUNT(*) FROM verification_records "
                  "WHERE review_status = 'Pending'")[0][0]
    if waiting:
        st.warning(f"{waiting} case(s) waiting in Manual Review.")
    if rows:
        st.dataframe(table(rows, ["Time", "Person", "Status", "Note"]),
                     hide_index=True, use_container_width=True)
    else:
        st.caption("No automatic detections yet.")


def auto_camera_tab():
    st.write("The camera is analysed continuously. Known students and staff "
             "are logged automatically. Uncertain faces and strangers are "
             "photographed and sent to Manual Review. Keep this page open "
             "while the entrance is in use.")
    strictness = st.slider(
        "Match strictness (lower = stricter)", 0.35, 0.60, 0.50, 0.01,
        help="A face closer than this to an enrolled person is a match. "
             "Faces within 0.10 above it are 'uncertain' and go to staff.")
    check_uniform = st.checkbox("Check student uniform", value=True)
    engine = get_engine()
    camera = webrtc_streamer(
        key="entrance-camera", mode=WebRtcMode.SENDRECV,
        rtc_configuration=RTC_CONFIG, async_processing=True,
        media_stream_constraints={"video": {"width": {"ideal": 1920},
                                            "height": {"ideal": 1080}},
                                  "audio": False},
        video_processor_factory=lambda: CameraProcessor(engine))
    if camera.video_processor:
        analyser = camera.video_processor.analyser
        analyser.match_distance = strictness
        analyser.uncertain_distance = strictness + 0.10
        analyser.check_uniform = check_uniform
        if analyser.enrolled == 0:
            st.warning("No faces are enrolled yet, so every face will be "
                       "treated as a stranger. Enrol people in Settings.")
        if camera.video_processor.error:
            st.error(f"Analysis problem: {camera.video_processor.error}")
    auto_activity()


# Screens 2 and 3
def live_verification():
    header("Live Verification",
           "Automatic face recognition with college ID records")
    auto_tab, face_tab, uniform_tab = st.tabs(
        ["Automatic Camera", "Manual Fallback", "Uniform Verification"])

    with auto_tab:
        auto_camera_tab()

    with face_tab:
        st.info("Fallback for when the automatic camera cannot be used: "
                "the operator confirms the face match by eye.")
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
                person = find_person(college_id)
                if not college_id:
                    st.error("Enter a college ID.")
                elif person and face == "Matched" and photo:
                    person_type, person_id, name, department = person
                    add_entry(person_type, person_id, name, "Face + ID match",
                              "Verified", "Matched", "Matched")
                    st.success(f"MATCH: {name}, {department}")
                else:
                    reason = ("College ID mismatch" if not person else
                              "Face match uncertain")
                    person_type, person_id, name = (
                        person[:3] if person else
                        ("Unknown", college_id, "Unknown case"))
                    add_entry(person_type, person_id, name, "Manual review",
                              "Pending", face,
                              "Matched" if person else "Not found", reason)
                    st.warning(f"Sent to manual review: {reason}")

    with uniform_tab:
        st.info("Photograph the student's full body: face, shirt and "
                "trousers. The automatic camera also runs this check.")
        st.warning("Supporting check only. Unclear results go to staff review.")
        with st.form("uniform_form", clear_on_submit=True):
            college_id = st.text_input("College ID of a student verified today")
            photo = st.camera_input("Photo of the student")
            if st.form_submit_button("Save uniform check"):
                person = find_person(college_id.strip())
                rows = []
                if person and person[0] == "Student":
                    rows = run(
                        "SELECT entry_id, verification_id FROM entry_records "
                        "WHERE person_id = ? AND person_type = 'Student' AND "
                        "entry_time LIKE ? ORDER BY entry_id DESC LIMIT 1",
                        (person[1], today() + "%"))
                image = (cv2.imdecode(np.frombuffer(photo.getvalue(), np.uint8),
                                      cv2.IMREAD_COLOR) if photo else None)
                faces = get_engine().analyse(image) if image is not None else []
                if not rows:
                    st.error("Verify this student's face and ID first.")
                elif len(faces) != 1:
                    st.error("Take a photo showing exactly one clear face.")
                else:
                    result = uniform_check.check(image, faces[0].box).label
                    entry_id, verification_id = rows[0]
                    run("UPDATE verification_records SET uniform_status = ? "
                        "WHERE verification_id = ?", (result, verification_id))
                    if result != "Uniform":
                        status = ("Improper" if result == "Improper"
                                  else "Pending")
                        # never close a case that is open for a face problem
                        state = run("SELECT review_status, reason FROM "
                                    "verification_records WHERE "
                                    "verification_id = ?", (verification_id,))[0]
                        if (state[0] != "Pending"
                                or str(state[1]).startswith("Uniform")):
                            run("UPDATE verification_records SET "
                                "review_status = ?, reason = ? "
                                "WHERE verification_id = ?",
                                (status, f"Uniform {result.lower()}",
                                 verification_id))
                            run("UPDATE entry_records SET entry_status = ? "
                                "WHERE entry_id = ?", (status, entry_id))
                    st.success(f"Uniform check saved: {result}")


# Screen 4
def visitors():
    header("Visitor Registration", "Register visitors and record visit purpose")
    right, left = st.columns([2, 3])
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
    with right.container(key="card_pass"):
        st.subheader("Visitor pass preview")
        st.markdown(
            '<div class="card">Campus visitor'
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
                "verification_date, photo_path FROM verification_records "
                "WHERE review_status = 'Pending' ORDER BY verification_id DESC")
    if not cases:
        st.success("The review queue is empty.")
        return
    left, right = st.columns([2, 3])
    with left.container(key="card_queue", height=520):
        st.subheader("Review queue")
        chosen = st.radio("Open cases", cases, label_visibility="collapsed",
                          format_func=lambda c: f"Case #MR-{c[0]:03d}: {c[3]}")
    verification_id, person_id, person_type, reason, when, photo = chosen
    with right.container(key="card_case"):
        st.subheader("Case details")
        st.write(f"**MR-{verification_id:03d}** | :red[{reason}]")
        st.write(f"Type: {person_type}")
        st.write(f"ID reference: {person_id}")
        st.write(f"Recorded: {when}")
        if photo and os.path.exists(photo):
            st.image(photo, caption="Snapshot from the entrance camera")
        st.text_input("Reviewer name", key="reviewer")
        approve, reject = st.columns(2)
        approve.button("Approve", on_click=decide, use_container_width=True,
                       args=(verification_id, person_id, "Approved"))
        reject.button("Reject", on_click=decide, use_container_width=True,
                      args=(verification_id, person_id, "Rejected"))
        st.caption("Decision and reviewer details are recorded.")


DECISIONS = ["Verified", "Approved", "Rejected", "Pending", "Improper"]


def entry_log():
    rows = run(
        "SELECT e.entry_id, e.entry_time, e.name, e.person_id, e.method, "
        "e.entry_status, CASE WHEN v.photo_path = 'expired' THEN 'Expired' "
        "WHEN v.photo_path IS NOT NULL AND v.photo_path <> '' THEN 'Yes' "
        "ELSE '-' END FROM entry_records e LEFT JOIN verification_records v "
        "ON v.verification_id = e.verification_id ORDER BY e.entry_time DESC")
    return table(rows, ["ID", "Time", "Person / Visitor", "ID Reference",
                        "Verification", "Decision", "Snapshot"])


def entry_detail(entry_id):
    rows = run(
        "SELECT e.entry_time, e.name, e.person_type, e.person_id, e.method, "
        "e.entry_status, v.face_status, v.id_status, v.uniform_status, "
        "v.reason, v.reviewer, v.photo_path, v.match_distance "
        "FROM entry_records e LEFT JOIN verification_records v "
        "ON v.verification_id = e.verification_id WHERE e.entry_id = ?",
        (entry_id,))
    if not rows:
        st.info("Entry not found.")
        return
    (when, name, person_type, person_id, method, status, face, id_status,
     uniform, reason, reviewer, photo, distance) = rows[0]
    fields = [
        ("Time", when), ("Name", name), ("Type", person_type),
        ("ID reference", person_id), ("Method", method),
        ("Decision", status), ("Face check", face), ("ID check", id_status),
        ("Uniform check", uniform), ("Note", reason),
        ("Match distance (lower = closer)",
         f"{distance:.2f}" if distance is not None else None),
        ("Reviewed by", reviewer)]
    details = pd.DataFrame({"Field": [f for f, _ in fields],
                            "Value": [str(v) if v not in (None, "") else "-"
                                      for _, v in fields]})
    if photo == "expired":
        st.info(f"Picture deleted after {RETENTION_DAYS} days "
                "(retention policy). The log entry is kept.")
    elif photo and os.path.exists(photo):
        st.image(photo, caption="What the entrance camera saw and analysed. "
                 "Left: the scene with the face boxed. Right: the face crop "
                 "and the result. Hover over the picture and click the "
                 "arrows to enlarge.")
    elif photo:
        st.warning("The picture file is missing.")
    else:
        st.caption("No camera picture was stored for this entry "
                   "(for example a manual or visitor entry).")
    st.table(details.set_index("Field"))


@st.dialog("Entry details", width="large")
def entry_dialog(entry_id):
    entry_detail(entry_id)


SNAPSHOT_LABELS = {"Yes": ":green[Yes]", "Expired": ":gray[Expired]",
                   "-": ":gray[None]"}
PAGE_SIZE = 15
COLUMN_WIDTHS = [2.3, 2, 2, 2.6, 1.5, 1.4, 1.2]


# Screen 6
def entry_records():
    header("Entry Records & Reports",
           "Searchable digital logs and administrative summaries")
    with st.container(key="card_log"):
        st.subheader("Entry log")
        search = st.text_input("Search name / ID / date")
        shown = st.pills("Show decisions", DECISIONS,
                         selection_mode="multi")
        data = entry_log()
        if shown:                      # nothing selected = show everything
            data = data[data["Decision"].isin(shown)]
        if search:
            matches = data.drop(columns="ID").astype(str).apply(
                lambda column: column.str.contains(search, case=False, regex=False))
            data = data[matches.any(axis=1)]
        data = data.reset_index(drop=True)

        pages = max(1, -(-len(data) // PAGE_SIZE))
        page = 1
        if pages > 1:
            page = st.number_input(f"Page (1 to {pages})", min_value=1,
                                   max_value=pages, value=1)
        st.caption(f"{len(data)} entries. Click View beside an entry to see "
                   "the picture the camera took and the details. Pictures "
                   f"are deleted automatically after {RETENTION_DAYS} days; "
                   "the log entry itself is kept.")

        labels = ["Time", "Person / Visitor", "ID Reference", "Verification",
                  "Decision", "Snapshot", ""]
        for column, label in zip(st.columns(COLUMN_WIDTHS), labels):
            column.markdown(f"**{label}**")
        if data.empty:
            st.info("No entries match.")
        first_row = (page - 1) * PAGE_SIZE
        for _, row in data.iloc[first_row:first_row + PAGE_SIZE].iterrows():
            cells = st.columns(COLUMN_WIDTHS, vertical_alignment="center")
            for cell, name in zip(cells, ["Time", "Person / Visitor",
                                          "ID Reference", "Verification"]):
                cell.write(row[name])
            cells[4].markdown(f'<span class="chip {row["Decision"]}">'
                              f'{row["Decision"]}</span>', unsafe_allow_html=True)
            cells[5].markdown(SNAPSHOT_LABELS.get(row["Snapshot"], "-"))
            if cells[6].button("View", key=f"view_{row['ID']}"):
                entry_dialog(int(row["ID"]))
        st.download_button("Export", data.drop(columns="ID").to_csv(index=False),
                           "entry_log.csv", "text/csv", type="primary")

    data = entry_log()
    st.subheader("Summary of all records")
    left, right = st.columns(2)
    left.dataframe(data["Decision"].value_counts(), use_container_width=True)
    right.dataframe(data["Verification"].value_counts(), use_container_width=True)

def settings():
    header("Settings", "Register people and manage sample data")
    (student_tab, staff_tab, face_tab, uniform_tab, privacy_tab,
     data_tab) = st.tabs(
        ["Student Registration", "Staff Registration", "Face Enrolment",
         "Uniform Calibration", "Privacy", "Sample Data"])
    with student_tab:
        register("students", "student_id", "Student ID", "year", "Year",
                 ["1st Year", "2nd Year", "3rd Year"])
    with staff_tab:
        register("staff", "staff_id", "Staff ID", "designation", "Designation",
                 ["Lecturer", "Professor", "Office Staff", "Other"])
    with face_tab:
        enrol_faces()
    with uniform_tab:
        calibrate_uniform()
    with privacy_tab:
        privacy_settings()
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


def enrol_faces():
    people = run("SELECT 'Student', student_id, name, college_id FROM students "
                 "UNION ALL SELECT 'Staff', staff_id, name, college_id "
                 "FROM staff ORDER BY 3")
    if not people:
        st.info("Register a student or staff member first, then enrol "
                "their face here.")
        return
    person_type, person_id, name, college_id = st.selectbox(
        "Person", people, format_func=lambda p: f"{p[2]} ({p[0]}, {p[3]})")
    st.caption(f"Face photos saved for this person: "
               f"{face_count(person_type, person_id)}")
    st.write("Use 3 to 5 clear, front-facing photos in good light, with "
             "slightly different angles. Each photo must show one face only.")
    uploaded = st.file_uploader("Upload photos", type=["jpg", "jpeg", "png"],
                                accept_multiple_files=True)
    shot = st.camera_input("Or take a photo now")
    save, remove = st.columns(2)
    if save.button("Save face data", type="primary"):
        files = list(uploaded) + ([shot] if shot else [])
        if not files:
            st.error("Add at least one photo.")
        saved = 0
        for file in files:
            image = cv2.imdecode(np.frombuffer(file.getvalue(), np.uint8),
                                 cv2.IMREAD_COLOR)
            faces = get_engine().analyse(image) if image is not None else []
            if len(faces) != 1:
                st.warning(f"{file.name}: found {len(faces)} faces, skipped. "
                           "Each photo needs exactly one clear face.")
            else:
                save_face(person_type, person_id, name, faces[0].encoding)
                saved += 1
        if saved:
            st.success(f"Saved {saved} face photo(s) for {name}.")
    if remove.button("Remove this person's face data"):
        clear_faces(person_type, person_id)
        st.success("Face data removed.")

def calibrate_uniform():
    st.write("Upload photos of the student uniform, taken where the entrance "
             "camera is. Show the face and clothing, or use full-body photos "
             "on a plain white background. This replaces the saved colours.")
    files = st.file_uploader("Uniform photos", type=["jpg", "jpeg", "png"],
                             accept_multiple_files=True, key="uniform_files")
    if st.button("Calibrate uniform", disabled=not files):
        photos = []
        for file in files:
            image = cv2.imdecode(np.frombuffer(file.getvalue(), np.uint8),
                                 cv2.IMREAD_COLOR)
            if image is not None:
                photos.append((image, get_engine().analyse(image)))
        used = uniform_check.calibrate(photos)
        if used:
            st.success(f"Calibrated from {used} of {len(files)} photo(s).")
        else:
            st.error("No usable photo. The old colours were kept.")


def privacy_settings():
    st.write(f"Entry snapshots (verified, uncertain and unknown people) are "
             f"deleted automatically after {RETENTION_DAYS} days. The log "
             "entries are kept and marked 'Expired'. Enrolled face data is "
             "kept until you remove it in Face Enrolment.")
    stored = run("SELECT COUNT(*) FROM verification_records "
                 "WHERE photo_path NOT IN ('', 'expired')")[0][0]
    st.metric("Snapshots currently stored", stored)
    if st.button("Delete expired snapshots now"):
        removed = purge_old_captures()
        st.success(f"Removed {removed} expired snapshot(s).")
