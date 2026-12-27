"""Automatic entrance camera.

The camera feed is analysed continuously. For every face:
  * a known student or staff member is confirmed over several frames
    and a Verified entry is logged automatically;
  * an uncertain face or a stranger gets a snapshot saved and is sent to
    the Manual Review queue for authorised staff.

Nothing here approves an unknown person: those cases always go to staff.
"""
import os
import threading
import time
from collections import Counter, deque, namedtuple

import av
import cv2
import numpy as np
from streamlit_webrtc import VideoProcessorBase

import database
import face_engine as fe
import uniform_check

RESCAN_SECONDS = 60          # someone still in view is checked again
TRACK_TIMEOUT = 4.0          # seconds without seeing a face before its track ends
GALLERY_REFRESH = 10         # seconds between reloads of enrolled faces
STRANGER_SAME_PERSON = 0.50  # two stranger faces this close are the same person
SNAPSHOT_WIDTH = 1280        # saved snapshots are shrunk to this width
SNAP_SECONDS = 0.25           # how often a photo is taken for scanning
QUEUE_SIZE = 60              # photos waiting; the oldest is dropped first
MOTION_FRACTION = 0.04       # this much change means someone is moving
SURE_FACE_PIXELS = 48        # smaller faces are never accepted automatically

Note = namedtuple("Note", "box label state uniform", defaults=(None,))
UNIFORM_COLOURS = {"Uniform": (0, 170, 0), "Uncertain": (0, 200, 255),
                   "Improper": (0, 0, 230)}

# BGR colours for the on-screen boxes
COLOURS = {"analysing": (0, 200, 255), "verified": (0, 170, 0),
           "uncertain": (0, 140, 255), "stranger": (0, 0, 230),
           "uniform": (0, 140, 255),
           "far": (160, 160, 160)}


FONT = cv2.FONT_HERSHEY_SIMPLEX
PANEL_WIDTH = 340            # result panel beside the scene in saved pictures
MIN_PICTURE_HEIGHT = 560
TITLES = {"verified": "ACCEPTED", "uncertain": "UNCERTAIN",
          "stranger": "UNKNOWN PERSON", "uniform": "CHECK UNIFORM"}


def build_evidence(frame, box, state, lines):
    """The picture saved as proof. Left: what the camera saw, with the face
    boxed. Right: the face crop that was analysed and the result."""
    colour = COLOURS[state]
    left, top, right, bottom = box
    scene = frame.copy()
    cv2.rectangle(scene, (left, top), (right, bottom), colour, 3)
    margin = int(0.25 * (right - left))
    crop = frame[max(top - margin, 0):bottom + margin,
                 max(left - margin, 0):right + margin]
    if scene.shape[1] > SNAPSHOT_WIDTH:               # keep files small
        scale = SNAPSHOT_WIDTH / scene.shape[1]
        scene = cv2.resize(scene, None, fx=scale, fy=scale)

    height = max(scene.shape[0], MIN_PICTURE_HEIGHT)
    picture = np.full((height, scene.shape[1] + PANEL_WIDTH, 3), 35, np.uint8)
    picture[:scene.shape[0], :scene.shape[1]] = scene
    x = scene.shape[1] + 10

    cv2.rectangle(picture, (scene.shape[1], 0), (picture.shape[1], 46), colour, -1)
    cv2.putText(picture, TITLES[state], (x, 32), FONT, 0.8, (255, 255, 255), 2)
    y = 62
    if crop.size:
        side = PANEL_WIDTH - 20
        k = min(side / crop.shape[1], side / crop.shape[0])
        small = cv2.resize(crop, (int(crop.shape[1] * k), int(crop.shape[0] * k)))
        picture[y:y + small.shape[0], x:x + small.shape[1]] = small
        y += small.shape[0] + 30
    for text in lines:
        text = text.encode("ascii", "replace").decode()[:26]
        cv2.putText(picture, text, (x, y), FONT, 0.55, (255, 255, 255), 1)
        y += 26
    return picture

class Track:
    """One face followed across frames."""
    _counter = 0

    def __init__(self, box, now):
        Track._counter += 1
        self.id = Track._counter
        self.box = box
        self.last_seen = now
        self.started = now
        self.results = []          # one fe.Result per analysed frame
        self.encodings = []
        self.uniforms = []         # one UniformResult per analysed frame
        self.best_sharpness = -1.0
        self.best_frame = None
        self.best_box = box
        self.done = False
        self.state = "analysing"
        self.label = "Analysing..."


def _overlap(a, b):
    """Intersection-over-union of two boxes."""
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, right - left) * max(0, bottom - top)
    union = ((a[2] - a[0]) * (a[3] - a[1]) +
             (b[2] - b[0]) * (b[3] - b[1]) - inter)
    return inter / union if union else 0.0


class EntryAnalyser:
    def __init__(self, engine, match_distance=fe.MATCH_DISTANCE,
                 uncertain_distance=fe.UNCERTAIN_DISTANCE,
                 confirm_frames=2, decide_frames=5,
                 person_cooldown=60, review_cooldown=60,
                 check_uniform=True):
        self.engine = engine
        self.match_distance = match_distance
        self.uncertain_distance = uncertain_distance
        self.confirm_frames = confirm_frames      # agreeing frames to confirm someone
        self.decide_frames = decide_frames        # frames before giving up -> staff
        self.person_cooldown = person_cooldown    # don't log the same person again
        self.review_cooldown = review_cooldown    # don't re-send the same stranger
        self.check_uniform = check_uniform
        self.tracks = []
        self.gallery = fe.Gallery()
        self._gallery_time = 0.0
        self.last_logged = {}      # person -> time of last Verified entry
        self.last_flagged = {}     # person -> time of last uniform case
        self.last_review = {}      # person -> time of last uncertain case
        self.recent_strangers = []  # (encoding, time)
        self.bodies = []           # uniforms seen without a face
        self.last_body = -1e9
        self.last_seen_person = -1e9
        self.previous = None       # last photo, small and grey
        self.motion = None         # [start, last moved, amount, photo, seen]
        self.zoom = True           # search enlarged sections too

    @property
    def enrolled(self):
        return len(set(self.gallery.people))

    # ---- main entry point: call once per analysed frame ----
    def analyse(self, frame, now=None):
        now = now if now is not None else time.time()
        self._refresh_gallery(now)
        notes, used = [], set()
        # two separate searches: one for uniforms, one for faces
        shirts = (uniform_check.find_uniforms(frame)
                  if self.check_uniform else [])
        faces = self.engine.analyse(frame)
        if not faces and self.zoom:      # slow search only when needed
            faces = self.engine.analyse_zoomed(frame)
        self._watch_motion(frame, bool(faces or shirts), now)
        self.tracks = [t for t in self.tracks
                       if not (t.done and now - t.started >= RESCAN_SECONDS)]

        for face in faces:
            width = face.box[2] - face.box[0]
            if width < fe.MIN_FACE_PIXELS:
                notes.append(Note(face.box, "Come closer", "far"))
                continue
            track = self._find_track(face.box, used)
            if track is None:
                track = Track(face.box, now)
                self.tracks.append(track)
            used.add(track.id)
            track.box, track.last_seen = face.box, now

            # the body is checked on every frame, for everyone in view
            uniform = (uniform_check.check(frame, face.box)
                       if self.check_uniform else None)
            for shirt in shirts:
                if uniform_check.belongs_to(shirt, face.box):
                    uniform = uniform_check.UniformResult(
                        "Uniform", 1.0, shirt)
         
            if not track.done:
                self._observe(track, face, frame, uniform)
                self._decide(track, now)
            elif (track.state == "uniform" and uniform
                    and uniform.label == "Uniform"):
                track.uniforms.append(uniform)     # now dressed correctly
                self._verified(track, track.person, now)
            notes.append(Note(track.box, track.label, track.state, uniform))

        # someone who left before a decision is still submitted
        for track in self.tracks:
            if not track.done and now - track.last_seen >= TRACK_TIMEOUT:
                self._close(track, now)
        self.tracks = [t for t in self.tracks
                       if now - t.last_seen < TRACK_TIMEOUT]
        alone = [s for s in shirts
                 if not any(uniform_check.belongs_to(s, f.box) for f in faces)]
        notes += self._uniform_only(frame, alone, now)
        return notes

    def _watch_motion(self, frame, seen, now):
        """Keep photo proof of anyone who passes without being recognised."""
        small = cv2.GaussianBlur(cv2.cvtColor(
            cv2.resize(frame, (320, 180)), cv2.COLOR_BGR2GRAY), (5, 5), 0)
        previous, self.previous = self.previous, small
        if seen:
            self.last_seen_person = now
        if previous is None:
            return
        amount = float((cv2.absdiff(small, previous) > 25).mean())
        if amount >= MOTION_FRACTION:
            if self.motion is None:
                self.motion = [now, now, 0.0, None, False]
            self.motion[1] = now
            if amount > self.motion[2]:
                self.motion[2], self.motion[3] = amount, frame.copy()
        if self.motion is None:
            return
        self.motion[4] = self.motion[4] or seen
        start, moved, _, photo, was_seen = self.motion
        if now - moved < 2 and now - start < 10:
            return                        # still passing
        self.motion = None
        if was_seen or now - self.last_seen_person < 30 or \
                _open_reason("Movement, no face or uniform recognised"):
            return                        # already handled by face or uniform
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(start))
        height, width = photo.shape[:2]
        path = self._save_body(photo, (0, 0, width - 1, height - 1), stamp)
        database.add_entry(
            "Unknown", f"MOVE-{stamp}", "Unidentified passer-by",
            "Auto camera (review)", "Pending", face="Not seen",
            reason="Movement, no face or uniform recognised", photo=path)

    def _uniform_only(self, frame, shirts, now):
        """A uniform with no face: after a few sightings, ask staff."""
        notes = []
        self.bodies = [b for b in self.bodies if now - b[2] < TRACK_TIMEOUT]
        for shirt in shirts:
            body = next((b for b in self.bodies
                         if _overlap(shirt, b[0]) > 0.25), None)
            if body is None:
                body = [shirt, 0, now]          # box, sightings, last seen
                self.bodies.append(body)
            body[0], body[1], body[2] = shirt, body[1] + 1, now
            notes.append(Note(shirt, "Uniform - face not seen", "far"))
            if body[1] == 2 and \
                    now - self.last_body >= 60 and \
                    not _open_reason("Uniform seen, face not identified"):
                self.last_body = now
                stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
                photo = self._save_body(frame, shirt, stamp)
                database.add_entry(
                    "Unknown", f"BODY-{stamp}", "Person in uniform",
                    "Auto camera (review)", "Pending", face="Not seen",
                    reason="Uniform seen, face not identified",
                    uniform="Uniform", photo=photo)
        return notes

    def _save_body(self, frame, box, stamp):
        os.makedirs(database.CAPTURE_DIR, exist_ok=True)
        picture = frame.copy()
        cv2.rectangle(picture, box[:2], box[2:], COLOURS["uncertain"], 3)
        path = os.path.join(database.CAPTURE_DIR, f"{stamp}_body.jpg")
        cv2.imwrite(path, picture, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return path

    # ---- helpers ----
    def _refresh_gallery(self, now):
        if now - self._gallery_time >= GALLERY_REFRESH:
            self.gallery = fe.Gallery(database.load_faces())
            self._gallery_time = now

    def _find_track(self, box, used):
        best, best_score = None, 0.25
        for track in self.tracks:
            if track.id in used:
                continue
            score = _overlap(box, track.box)
            if score > best_score:
                best, best_score = track, score
        return best

    def _observe(self, track, face, frame, uniform):
        result = self.gallery.match(face.encoding, self.match_distance,
                                    self.uncertain_distance)
        if (result.status == "match"
                and face.box[2] - face.box[0] < SURE_FACE_PIXELS):
            result = result._replace(status="uncertain")
        track.results = (track.results + [result])[-15:]
        track.encodings.append(face.encoding)
        if uniform:
            track.uniforms.append(uniform)

        # keep the sharpest frame for the snapshot
        left, top, right, bottom = face.box
        crop = frame[top:bottom, left:right]
        if crop.size:
            sharpness = cv2.Laplacian(
                cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
            if sharpness > track.best_sharpness:
                track.best_sharpness = sharpness
                track.best_frame = frame.copy()
                track.best_box = face.box

    def _close(self, track, now):
        votes = Counter(r.person for r in track.results if r.status == "match")
        if votes:
            self._verified(track, votes.most_common(1)[0][0], now)
        else:
            self._needs_review(track, now)

    def _decide(self, track, now):
        votes = Counter(r.person for r in track.results if r.status == "match")
        if votes:
            person, count = votes.most_common(1)[0]
            latest = track.uniforms[-1].label if track.uniforms else None
            dressed = (self.check_uniform and person[0] == "Student"
                       and latest == "Uniform")
            # in uniform: accept on the first face match, without waiting
            if dressed and track.results[-1].person == person \
                    and track.results[-1].status == "match":
                self._verified(track, person, now)
                return
            if count >= self.confirm_frames and count * 2 > len(track.results):
                waiting = (self.check_uniform and person[0] == "Student"
                           and len(track.results) < self.decide_frames)
                if not waiting:        # give a student time to show the shirt
                    self._verified(track, person, now)
                return
        if len(track.results) >= self.decide_frames:
            self._needs_review(track, now)

    def _verified(self, track, person, now):
        person_type, person_id, name = person
        track.done, track.state, track.label = True, "verified", name
        track.person = person
        distance = min(r.distance for r in track.results
                       if r.status == "match" and r.person == person)
        status, reason, uniform = "Verified", "", "-"
        if person_type == "Student" and self.check_uniform and track.uniforms:
            uniform = track.uniforms[-1].label
            if uniform != "Uniform":
                # the middle of the recent results, so one bad frame
                # does not decide
                ranked = sorted(track.uniforms[-8:], key=lambda u: u.confidence)
                uniform = ranked[len(ranked) // 2].label
                if uniform == "Uniform":
                    uniform = "Uncertain"
                # improper is logged as such; uncertain goes to staff
                status = "Improper" if uniform == "Improper" else "Pending"
                reason = f"Uniform {uniform.lower()}"
                track.state = "uniform"
                track.label = (f"{name} - logged improper" if status == "Improper"
                               else f"{name} - sent to staff")
        # a flagged attempt must not block a later correct one
        log = self.last_logged if status == "Verified" else self.last_flagged
        if now - log.get(person, -1e9) < self.person_cooldown:
            return                       # already logged a moment ago
        log[person] = now
        if status == "Pending" and _has_open_case(person_id):
            return
        lines = [name, f"ID: {person_id} ({person_type})",
                 f"Match distance: {distance:.2f}", "Matches enrolled face",
                 f"Uniform: {uniform}",
                 time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))]
        database.add_entry(person_type, person_id, name,
                           "Auto face + ID record", status,
                           reason=reason, uniform=uniform,
                           face="Matched", id_status="Record found",
                           photo=self._save_snapshot(track, lines),
                           distance=distance)

    def _needs_review(self, track, now):
        track.done = True
        known = [r for r in track.results if r.distance is not None]
        closest = min(known, key=lambda r: r.distance) if known else None
        uncertain = closest is not None and closest.distance <= self.uncertain_distance
        mean_encoding = np.mean(track.encodings, axis=0)

        if uncertain:
            track.state, track.label = "uncertain", "Uncertain - sent to staff"
            person_id = closest.person[1]
            if _has_open_case(person_id) or _logged_recently(person_id, now):
                return
        else:
            track.state, track.label = "stranger", "Unknown - sent to staff"
            if _same_open_stranger(track.encodings):
                return

        when_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        if uncertain:
            lines = [f"Closest: {closest.person[2]}",
                     f"Match distance: {closest.distance:.2f}",
                     "Not sure - sent to staff", when_text]
        elif closest:
            lines = [f"Closest: {closest.person[2]}",
                     f"Match distance: {closest.distance:.2f}",
                     "Not an enrolled person", "Sent to staff", when_text]
        else:
            lines = ["No faces enrolled yet", "Sent to staff", when_text]
        photo = self._save_snapshot(track, lines)
        stamp = time.strftime("%H%M%S", time.localtime(now))
        if uncertain:
            person_type, person_id, name = closest.person
            database.add_entry(
                person_type, person_id, name, "Auto camera (review)",
                "Pending", face="Uncertain", id_status="Not confirmed",
                reason=f"Face match uncertain (closest: {name}, "
                       f"distance {closest.distance:.2f})", photo=photo,
                distance=closest.distance)
        else:
            database.add_entry(
                "Unknown", f"CAM-{time.strftime('%Y%m%d', time.localtime(now))}-"
                           f"{stamp}-{track.id}",
                "Unknown person", "Auto camera (review)", "Pending",
                face="Not matched", id_status="Not found",
                reason="Unknown person at entrance", photo=photo,
                distance=closest.distance if closest else None)
            newest = database.run(
                "SELECT MAX(verification_id) FROM verification_records")[0][0]
            OPEN_STRANGERS.append([newest, [mean_encoding]])

    def _save_snapshot(self, track, lines):
        os.makedirs(database.CAPTURE_DIR, exist_ok=True)
        picture = build_evidence(track.best_frame, track.best_box,
                                 track.state, lines)
        name = f"{time.strftime('%Y%m%d_%H%M%S')}_{track.state}_{track.id}.jpg"
        path = os.path.join(database.CAPTURE_DIR, name)
        cv2.imwrite(path, picture, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return path


def draw_notes(image, notes):
    """Draw boxes and labels on a BGR frame (in place)."""
    for box, label, state, uniform in notes:
        if uniform:
            _draw_uniform(image, box, uniform)
        left, top, right, bottom = box
        colour = COLOURS[state]
        cv2.rectangle(image, (left, top), (right, bottom), colour, 2)
        text = label.encode("ascii", "replace").decode()
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 2)
        y = max(top, h + 10)
        cv2.rectangle(image, (left, y - h - 10), (left + w + 8, y), colour, -1)
        cv2.putText(image, text, (left + 4, y - 5), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (255, 255, 255), 2)
    return image



def _draw_uniform(image, face_box, uniform):
    """Box the body and say what the uniform check sees."""
    colour = UNIFORM_COLOURS[uniform.label]
    if uniform.box:
        left, top, right, bottom = uniform.box
        cv2.rectangle(image, (left, top), (right, bottom), colour, 2)
        text = f"{uniform.label.upper()} {uniform.confidence:.0%}"
        y = max(bottom - 10, 20)
    else:
        left, text = face_box[0], "UNCERTAIN - show your chest"
        y = min(face_box[3] + 24, image.shape[0] - 8)
    cv2.putText(image, text, (left + 4, y), FONT, 0.7, colour, 2)

# Faces of unknown people whose case staff have not decided yet.
# Kept outside the camera so that pressing STOP / START does not forget them.
OPEN_STRANGERS = []            # [verification_id, [encodings]]


def _has_open_case(person_id):
    return bool(database.run(
        "SELECT 1 FROM verification_records WHERE person_id = ? "
        "AND review_status = 'Pending' LIMIT 1", (person_id,)))


def _logged_recently(person_id, now, seconds=300):
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - seconds))
    return bool(database.run(
        "SELECT 1 FROM entry_records WHERE person_id = ? "
        "AND entry_time >= ? LIMIT 1", (person_id, since)))


def _open_reason(reason):
    return bool(database.run(
        "SELECT 1 FROM verification_records WHERE reason = ? "
        "AND review_status = 'Pending' LIMIT 1", (reason,)))


def _same_open_stranger(encodings):
    """True if this face already has an undecided case."""
    mean = np.mean(encodings, axis=0)
    for case in list(OPEN_STRANGERS):
        if not database.run(
                "SELECT 1 FROM verification_records WHERE verification_id = ? "
                "AND review_status = 'Pending'", (case[0],)):
            OPEN_STRANGERS.remove(case)        # staff have decided it
        elif min(np.linalg.norm(e - mean) for e in case[1]) < STRANGER_SAME_PERSON:
            case[1] = (case[1] + [mean])[-8:]  # learn another view of them
            return True
    return False


class CameraProcessor(VideoProcessorBase):
    """Used by streamlit-webrtc: shows video smoothly while a background
    thread analyses the most recent frame."""

    def __init__(self, engine):
        self.analyser = EntryAnalyser(engine)
        self.error = ""
        self.faces_in_view = 0
        self._lock = threading.Lock()
        self._queue = deque(maxlen=QUEUE_SIZE)
        self._last_snap = 0.0
        self._last_kept = 0.0
        self._thumb = None
        self.status = ""
        self._notes = []
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def recv(self, frame):
        image = frame.to_ndarray(format="bgr24")
        now = time.time()
        with self._lock:
            if now - self._last_snap >= SNAP_SECONDS:
                self._last_snap = now
                thumb = cv2.cvtColor(cv2.resize(image, (160, 90)),
                                     cv2.COLOR_BGR2GRAY)
                changed = (self._thumb is None or
                           (cv2.absdiff(thumb, self._thumb) > 20).mean() > 0.01)
                # a still picture is only re-checked every 1.5 seconds
                if changed or now - self._last_kept >= 1.5:
                    self._thumb, self._last_kept = thumb, now
                    self._queue.append((now, cv2.imencode(
                        ".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])[1]))
            notes = list(self._notes)
            waiting = len(self._queue)
        draw_notes(image, notes)
        self.status = (f"Camera {image.shape[1]}x{image.shape[0]} | "
                       f"photos waiting: {waiting}")
        cv2.putText(image, self.status, (10, image.shape[0] - 12), FONT, 0.6,
                    (255, 255, 255), 1)
        return av.VideoFrame.from_ndarray(image, format="bgr24")

    def _loop(self):
        while not self._stop.is_set():
            with self._lock:
                item = self._queue.popleft() if self._queue else None
                backlog = len(self._queue)
            if item is None:
                time.sleep(0.03)
                continue
            try:
                # skip the slow zoom while photos are piling up
                self.analyser.zoom = backlog <= 2
                photo = cv2.imdecode(item[1], cv2.IMREAD_COLOR)
                notes = self.analyser.analyse(photo, now=item[0])
                self.error = ""
            except Exception as problem:      # keep the camera running
                notes, self.error = [], str(problem)
            with self._lock:
                self._notes = notes
                self.faces_in_view = len(notes)

    def on_ended(self):
        self._stop.set()
