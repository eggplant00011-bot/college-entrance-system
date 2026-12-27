import io
import os
import sqlite3
import tempfile
import zipfile

import database
import uniform_check

TABLES = {"students", "staff", "visitors", "verification_records",
          "entry_records", "face_encodings"}


def make_backup():
    """A ZIP of the database, uniform colours and snapshots, as bytes."""
    output = io.BytesIO()
    with tempfile.TemporaryDirectory() as folder, \
            zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        copy = os.path.join(folder, "college.db")
        source, target = database.connect_db(), sqlite3.connect(copy)
        source.backup(target)
        source.close()
        target.close()
        archive.write(copy, "college.db")
        if os.path.isfile(uniform_check.CONFIG_FILE):
            archive.write(uniform_check.CONFIG_FILE, "uniform_config.json")
        if os.path.isdir(database.CAPTURE_DIR):
            for name in os.listdir(database.CAPTURE_DIR):
                path = os.path.join(database.CAPTURE_DIR, name)
                if os.path.isfile(path):
                    archive.write(path, "captures/" + name)
    return output.getvalue()


def restore_backup(data):
    """Replace current data with a backup. Raises ValueError if it is bad."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive, \
                tempfile.TemporaryDirectory() as folder:
            copy = os.path.join(folder, "college.db")
            with open(copy, "wb") as file:
                file.write(archive.read("college.db"))
            source = sqlite3.connect(copy)
            try:
                found = {row[0] for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'")}
                if not TABLES <= found:
                    raise ValueError("This is not a backup from this app.")
                target = database.connect_db()
                source.backup(target)
                target.close()
            finally:
                source.close()

            os.makedirs(database.CAPTURE_DIR, exist_ok=True)
            for item in archive.namelist():
                name = os.path.basename(item)
                if item == "captures/" + name and name not in ("", ".", ".."):
                    path = os.path.join(database.CAPTURE_DIR, name)
                    with open(path, "wb") as file:
                        file.write(archive.read(item))
            if "uniform_config.json" in archive.namelist():
                with open(uniform_check.CONFIG_FILE, "wb") as file:
                    file.write(archive.read("uniform_config.json"))
    except (zipfile.BadZipFile, KeyError, sqlite3.DatabaseError):
        raise ValueError("The file is damaged or is not a backup.")

    database.create_tables()
    # snapshot paths must point at this server's captures folder
    rows = database.run(
        "SELECT verification_id, photo_path FROM verification_records "
        "WHERE photo_path IS NOT NULL AND photo_path NOT IN ('', 'expired')")
    for verification_id, path in rows:
        name = path.replace("\\", "/").split("/")[-1]
        database.run("UPDATE verification_records SET photo_path = ? "
                     "WHERE verification_id = ?",
                     (os.path.join(database.CAPTURE_DIR, name), verification_id))
