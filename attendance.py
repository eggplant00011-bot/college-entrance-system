from datetime import date

import streamlit as st

from database import now, run
from screens import DEPARTMENTS


def set_status(student_id, day, status, teacher):
    run("INSERT OR REPLACE INTO attendance_changes VALUES (?,?,?,?,?)",
        (student_id, day, status, teacher, now()))


def attendance():
    run("CREATE TABLE IF NOT EXISTS attendance_changes (student_id TEXT, "
        "day TEXT, status TEXT, changed_by TEXT, changed_at TEXT, "
        "PRIMARY KEY (student_id, day))")
    user = st.session_state.user
    st.title("Class Attendance")
    if user["role"] == "admin":
        department = st.selectbox("Department", DEPARTMENTS)
        year = st.selectbox("Year", ["1st Year", "2nd Year", "3rd Year"])
    else:
        department, year = user["department"], user["year"]
        st.caption(f"{department}, {year}")
    day = str(st.date_input("Date", max_value=date.today()))

    students = run("SELECT student_id, name FROM students WHERE "
                   "department = ? AND year = ? ORDER BY name",
                   (department, year))
    if not students:
        st.info("No students registered in this class.")
        return
    arrived = {row[0] for row in run(
        "SELECT person_id FROM entry_records WHERE person_type = 'Student' "
        "AND entry_status IN ('Verified', 'Approved') AND entry_time LIKE ?",
        (day + "%",))}
    changes = {row[0]: row[1:] for row in run(
        "SELECT student_id, status, changed_by FROM attendance_changes "
        "WHERE day = ?", (day,))}

    for student_id, name in students:
        automatic = "Present" if student_id in arrived else "Absent"
        status, source = changes.get(student_id, (automatic, "gate record"))
        other = "Absent" if status == "Present" else "Present"
        first, second, third = st.columns([3, 2, 2])
        first.write(f"**{name}** ({student_id})")
        second.write(f"{status} ({source})")
        third.button(f"Mark {other.lower()}", key=f"{day}_{student_id}",
                     on_click=set_status,
                     args=(student_id, day, other, user["name"]))
