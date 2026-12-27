import os
import random
import sqlite3
import time
from datetime import datetime, timedelta

import numpy as np

# The database folder sits next to this file
FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "database")
DB_PATH = os.path.join(FOLDER, "college.db")
# Snapshots of uncertain people and strangers are saved here
CAPTURE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "captures")

# Snapshots are deleted automatically after this many days
RETENTION_DAYS = 30

# Connect to the database
def connect_db():
    os.makedirs(FOLDER, exist_ok=True)
    connection = sqlite3.connect(DB_PATH)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


# Run one query and return the rows
def run(sql, values=()):
    connection = connect_db()
    with connection:
        rows = connection.execute(sql, values).fetchall()
    connection.close()
    return rows


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today():
    return datetime.now().strftime("%Y-%m-%d")


# Create all database tables
def uniform_check_on():
    """False only if staff switched the check off today."""
    rows = run("SELECT value FROM settings WHERE key = 'uniform_off_date'")
    return not rows or rows[0][0] != today()


def set_uniform_check(on):
    run("INSERT OR REPLACE INTO settings (key, value) VALUES "
        "('uniform_off_date', ?)", ("" if on else today(),))


def create_tables():
    run("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    run("""CREATE TABLE IF NOT EXISTS students (
        student_id TEXT PRIMARY KEY, name TEXT NOT NULL,
        department TEXT, year TEXT, college_id TEXT UNIQUE)""")
    run("""CREATE TABLE IF NOT EXISTS staff (
        staff_id TEXT PRIMARY KEY, name TEXT NOT NULL,
        department TEXT, designation TEXT, college_id TEXT UNIQUE)""")
    run("""CREATE TABLE IF NOT EXISTS visitors (
        visitor_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        purpose TEXT, person_to_meet TEXT, visit_date TEXT,
        status TEXT DEFAULT 'Pending')""")
    run("""CREATE TABLE IF NOT EXISTS verification_records (
        verification_id INTEGER PRIMARY KEY AUTOINCREMENT, person_type TEXT,
        person_id TEXT, face_status TEXT, id_status TEXT,
        uniform_status TEXT, review_status TEXT, verification_date TEXT)""")
    run("""CREATE TABLE IF NOT EXISTS entry_records (
        entry_id INTEGER PRIMARY KEY AUTOINCREMENT, person_type TEXT,
        person_id TEXT, entry_time TEXT, exit_time TEXT, entry_status TEXT)""")
    run("""CREATE TABLE IF NOT EXISTS face_encodings (
        face_id INTEGER PRIMARY KEY AUTOINCREMENT, person_type TEXT NOT NULL,
        person_id TEXT NOT NULL, name TEXT, encoding BLOB NOT NULL,
        created TEXT)""")

    # Extra columns needed by the blueprint screens
    extra = {
        "visitors": ["contact TEXT", "id_reference TEXT", "check_in TEXT",
                     "check_out TEXT"],
        "verification_records": ["reason TEXT", "reviewer TEXT", "photo_path TEXT",
                                 "match_distance REAL", "review_note TEXT"],
        "entry_records": ["name TEXT", "method TEXT", "verification_id INTEGER"],
    }
    for table, columns in extra.items():
        existing = [row[1] for row in run(f"PRAGMA table_info({table})")]
        for column in columns:
            if column.split()[0] not in existing:
                run(f"ALTER TABLE {table} ADD COLUMN {column}")


# Save one verification and its entry record together
def add_entry(person_type, person_id, name, method, status,
              face="-", id_status="-", reason="", when=None, photo="",
              distance=None, uniform="-"):
    when = when or now()
    connection = connect_db()
    with connection:
        cursor = connection.execute("""
            INSERT INTO verification_records (person_type, person_id,
            face_status, id_status, uniform_status, review_status,
            verification_date, reason, photo_path, match_distance)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (person_type, person_id, face, id_status, uniform, status, when,
             reason, photo, distance))
        connection.execute("""
            INSERT INTO entry_records (person_type, person_id, entry_time,
            entry_status, name, method, verification_id)
            VALUES (?,?,?,?,?,?,?)""",
            (person_type, person_id, when, status, name, method,
             cursor.lastrowid))
    connection.close()


# Look up a college ID in students, then staff
def find_person(college_id):
    for table, person_type, key in [("students", "Student", "student_id"),
                                    ("staff", "Staff", "staff_id")]:
        rows = run(f"SELECT {key}, name, department FROM {table} "
                   "WHERE college_id = ?", (college_id,))
        if rows:
            return (person_type,) + rows[0]
    return None

# Delete snapshots older than the retention period (log rows are kept)
def purge_old_captures(days=RETENTION_DAYS):
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    folder = os.path.abspath(CAPTURE_DIR)
    rows = run("SELECT verification_id, photo_path FROM verification_records "
               "WHERE photo_path IS NOT NULL AND photo_path NOT IN ('', 'expired') "
               "AND verification_date < ?", (cutoff,))
    for verification_id, path in rows:
        # only ever delete files inside the captures folder
        if os.path.abspath(path).startswith(folder + os.sep):
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
        run("UPDATE verification_records SET photo_path = 'expired' "
            "WHERE verification_id = ?", (verification_id,))
    # also remove stray old files that no record points to
    if os.path.isdir(folder):
        limit = time.time() - days * 86400
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if os.path.isfile(path) and os.path.getmtime(path) < limit:
                os.remove(path)
    return len(rows)

# Face data used by the automatic camera
def save_face(person_type, person_id, name, encoding):
    run("INSERT INTO face_encodings (person_type, person_id, name, encoding, "
        "created) VALUES (?,?,?,?,?)",
        (person_type, person_id, name,
         np.asarray(encoding, dtype=np.float64).tobytes(), now()))


def load_faces():
    """Every enrolled encoding as (type, id, name, array)."""
    rows = run("SELECT person_type, person_id, name, encoding "
               "FROM face_encodings")
    return [(t, i, n, np.frombuffer(blob, dtype=np.float64))
            for t, i, n, blob in rows]


def face_count(person_type, person_id):
    return run("SELECT COUNT(*) FROM face_encodings WHERE person_type = ? "
               "AND person_id = ?", (person_type, person_id))[0][0]


def clear_faces(person_type, person_id):
    run("DELETE FROM face_encodings WHERE person_type = ? AND person_id = ?",
        (person_type, person_id))


# Sample rows that reproduce the numbers shown in the blueprint
def load_sample_data():
    remove_sample_data()
    hourly = {7: 17, 8: 28, 9: 40, 10: 52, 11: 44, 12: 32, 13: 21, 14: 14}
    kinds = ["Verified"] * 219 + ["Pending"] * 12 + ["Visitor"] * 17
    random.Random(6).shuffle(kinds)
    hours = [hour for hour, count in hourly.items() for _ in range(count)]
    reasons = ["Face match uncertain", "College ID mismatch",
               "Unknown person", "Uniform check unclear"]
    for number, (hour, kind) in enumerate(zip(hours, kinds)):
        when = f"{today()} {hour:02d}:{number % 60:02d}:00"
        code = f"DEMO-{number:04d}"
        if kind == "Visitor":
            add_entry("Visitor", code, "Sample Visitor",
                      "Visitor registration", "Approved", when=when)
        elif kind == "Pending":
            add_entry("Unknown", code, "Unknown case", "Manual review",
                      "Pending", reason=reasons[number % 4], when=when)
        else:
            add_entry("Student", code, "Sample Student", "Face + ID match",
                      "Verified", "Matched", "Matched", when=when)


def remove_sample_data():
    run("DELETE FROM entry_records WHERE person_id LIKE 'DEMO-%'")
    run("DELETE FROM verification_records WHERE person_id LIKE 'DEMO-%'")
