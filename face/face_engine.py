"""Face detection, encoding and matching (dlib). 

Everything that touches the AI models lives here so the rest of the app
only deals with plain results. Distances are dlib face-descriptor
distances: lower means more similar. The usual rule of thumb is that
0.6 or less is the same person; we use a stricter limit for entry.
"""
import threading
from collections import namedtuple

import cv2
import dlib
import face_recognition_models as models
import numpy as np

# Defaults, adjustable from the Live Verification screen
MATCH_DISTANCE = 0.50       # at or below this: confident match
UNCERTAIN_DISTANCE = 0.60   # between the two limits: uncertain
MIN_MARGIN = 0.04           # best person must beat the runner-up by this much
DETECT_WIDTH = 1280         # wider search finds faces farther away
ZOOM_MAX_PIXELS = 60       # zoom is only for far (small) faces
CNN_WIDTH = 480            # picture width for the second, neural detector
MIN_SCORE = 0.25           # detector confidence; weak guesses are ignored
MIN_FACE_PIXELS = 24        # smaller faces are "too far" to judge

Face = namedtuple("Face", "box encoding")            # box = (left, top, right, bottom)
Result = namedtuple("Result", "status person distance")
# status: "match" | "uncertain" | "unknown"
# person: (person_type, person_id, name) of the closest enrolled person, or None


class FaceEngine:
    """Wraps the dlib models. One shared instance is safe across threads."""

    def __init__(self):
        self._detector = dlib.get_frontal_face_detector()
        self._neural = dlib.cnn_face_detection_model_v1(
            models.cnn_face_detector_model_location())
        self._shapes = dlib.shape_predictor(
            models.pose_predictor_five_point_model_location())
        self._recognizer = dlib.face_recognition_model_v1(
            models.face_recognition_model_location())
        self._lock = threading.Lock()

    def analyse_zoomed(self, bgr_image):
        """Also search four enlarged, overlapping parts of the picture,
        which finds faces too small to see in the whole view."""
        faces = []               # used when the whole view shows nobody
        height, width = bgr_image.shape[:2]
        tile_w, tile_h = int(width * 0.6), int(height * 0.6)
        for x in (0, width - tile_w):
            for y in (0, height - tile_h):
                tile = bgr_image[y:y + tile_h, x:x + tile_w]
                tile = cv2.resize(tile, None, fx=1.6, fy=1.6,
                                  interpolation=cv2.INTER_CUBIC)
                for face in self.analyse(tile, tile.shape[1], deep=False):
                    left, top, right, bottom = (int(v / 1.6) for v in face.box)
                    box = (left + x, top + y, right + x, bottom + y)
                    cut_off = (left <= 2 or top <= 2 or
                               right >= tile_w - 2 or bottom >= tile_h - 2)
                    # a big "face" here is usually part of a close one
                    if cut_off or right - left > ZOOM_MAX_PIXELS:
                        continue
                    centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
                    if not any(f.box[0] <= centre[0] <= f.box[2] and
                               f.box[1] <= centre[1] <= f.box[3]
                               for f in faces):
                        faces.append(Face(box, face.encoding))
        return faces

    def analyse(self, bgr_image, detect_width=DETECT_WIDTH, deep=True):
        """Find every face in a BGR image and return a list of Face."""
        height, width = bgr_image.shape[:2]
        scale = min(1.0, detect_width / width)
        small = (cv2.resize(bgr_image, None, fx=scale, fy=scale)
                 if scale < 1.0 else bgr_image)
        rgb = np.ascontiguousarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
        faces = []
        with self._lock:
            full = np.ascontiguousarray(
                cv2.cvtColor(bgr_image, cv2.COLOR_BGR2RGB))
            # upsampling once finds faces about half the size
            rects, scores, _ = self._detector.run(rgb, 1, 0.0)
            rects = [r for r, sc in zip(rects, scores) if sc >= MIN_SCORE]
            if not rects and deep:
                # slower, but finds tilted, dim and very close faces
                shrink = min(1.0, CNN_WIDTH / rgb.shape[1])
                image = np.ascontiguousarray(
                    cv2.resize(rgb, None, fx=shrink, fy=shrink))
                rects = [dlib.rectangle(
                    int(d.rect.left() / shrink), int(d.rect.top() / shrink),
                    int(d.rect.right() / shrink), int(d.rect.bottom() / shrink))
                    for d in self._neural(image, 0) if d.confidence >= 0.6]
            for rect in rects:
                # describe the face from the full-size picture: more detail
                large = dlib.rectangle(
                    int(rect.left() / scale), int(rect.top() / scale),
                    int(rect.right() / scale), int(rect.bottom() / scale))
                shape = self._shapes(full, large)
                encoding = np.array(
                    self._recognizer.compute_face_descriptor(full, shape, 1))
                box = (max(int(rect.left() / scale), 0),
                       max(int(rect.top() / scale), 0),
                       min(int(rect.right() / scale), width),
                       min(int(rect.bottom() / scale), height))
                faces.append(Face(box, encoding))
        return faces


class Gallery:
    """All enrolled face encodings, with a nearest-person search."""

    def __init__(self, rows=()):
        # rows: (person_type, person_id, name, encoding_array)
        self.people = [(r[0], r[1], r[2]) for r in rows]
        self.encodings = (np.array([r[3] for r in rows])
                          if rows else np.empty((0, 128)))

    def __len__(self):
        return len(self.people)

    def match(self, encoding, match_distance=MATCH_DISTANCE,
              uncertain_distance=UNCERTAIN_DISTANCE):
        if not len(self.people):
            return Result("unknown", None, None)
        distances = np.linalg.norm(self.encodings - encoding, axis=1)

        # Best distance per person (a person can have several photos)
        best = {}
        for person, distance in zip(self.people, distances):
            if person not in best or distance < best[person]:
                best[person] = float(distance)
        ranked = sorted(best.items(), key=lambda item: item[1])
        person, distance = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 9.0

        if distance <= match_distance and runner_up - distance >= MIN_MARGIN:
            return Result("match", person, distance)
        if distance <= uncertain_distance:
            return Result("uncertain", person, distance)
        return Result("unknown", person, distance)
