"""Uniform check (supporting check only).

Compares the clothing below a detected face with the calibrated uniform
colours. Unclear results go to staff review; nobody is auto-rejected.
"""
import json
import os
from collections import namedtuple

import cv2
import numpy as np

CONFIG_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "uniform_config.json")
DATASET_DIR = os.path.join(os.path.dirname(CONFIG_FILE), "uniform_dataset")
_dataset_profile = None
CONF_VERIFIED = 0.70   # at or above this -> verified
CONF_UNCLEAR = 0.40    # between the two -> unclear

# Regions measured in face heights below the chin: (top, bottom, half width)
REGIONS = {"upper": (0.4, 1.8, 0.8), "lower": (4.0, 5.5, 0.7)}

# label: "Uniform" | "Uncertain" | "Improper"
# box: the shirt area (left, top, right, bottom), or None if not visible
UniformResult = namedtuple("UniformResult", "label confidence box")


def load_profile():
    """Colours from the photo dataset, else the saved colours."""
    if _dataset_profile:
        return _dataset_profile
    with open(CONFIG_FILE) as f:
        return json.load(f)["Student"]


def use_dataset(analyse):
    """Learn the uniform colours from the photos in uniform_dataset/.

    analyse finds the faces in a picture. Returns the number of photos used;
    with no usable photo the saved colours stay in use.
    """
    global _dataset_profile
    photos = []
    if os.path.isdir(DATASET_DIR):
        for name in sorted(os.listdir(DATASET_DIR)):
            if name.lower().endswith((".jpg", ".jpeg", ".png")):
                image = cv2.imread(os.path.join(DATASET_DIR, name))
                if image is not None:
                    photos.append((image, analyse(image)))
    profile, used = calibrate(photos)
    _dataset_profile = profile
    return used


def _region(image, box, part):
    """The clothing area, or None if too little of it is in the picture."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    start, end, half = REGIONS[part]
    y1, y2 = int(bottom + start * height), int(bottom + end * height)
    centre = (left + right) / 2
    x1 = max(int(centre - half * width), 0)
    x2 = min(int(centre + half * width), image.shape[1])
    crop = image[y1:min(y2, image.shape[0]), x1:x2]
    if crop.size == 0 or crop.shape[0] < max(20, 0.3 * (y2 - y1)):
        return None
    return crop


def _score(crop, limits):
    mask = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV),
                       np.array(limits[0]), np.array(limits[1]))
    return min(1.0, float(mask.mean()) / 255 / 0.60)

def _box(image, face_box):
    """Where the shirt area sits in the picture, for drawing."""
    left, top, right, bottom = face_box
    start, end, half = REGIONS["upper"]
    centre, width = (left + right) / 2, right - left
    height = bottom - top
    return (max(int(centre - half * width), 0), int(bottom + start * height),
            min(int(centre + half * width), image.shape[1]),
            min(int(bottom + REGIONS["lower"][1] * height), image.shape[0]))

def check(image, face_box):
    profile = load_profile()
    upper = _region(image, face_box, "upper")
    if upper is None:                      # shirt not visible
        return UniformResult("Uncertain", 0.0, None)
    shirt = _score(upper, profile["upper"])
    lower = _region(image, face_box, "lower")
    trousers = None if lower is None else _score(lower, profile["lower"])
    # the uniform is shirt AND trousers: each has to pass on its own
    if shirt < CONF_UNCLEAR or (trousers is not None and trousers < 0.30):
        label = "Improper"
    elif trousers is None or shirt < CONF_VERIFIED or trousers < 0.60:
        label = "Uncertain"
    else:
        label = "Uniform"
    confidence = min(shirt, trousers or 0.0)
    return UniformResult(label, round(confidence, 2), _box(image, face_box))


def find_uniforms(image):
    """Search the whole picture for uniforms, without using faces.

    A uniform is a shirt-coloured area with trouser colour right below it.
    Returns a list of boxes (left, top, right, bottom) around the shirts.
    """
    profile = load_profile()
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    masks = {part: cv2.inRange(hsv, np.array(limits[0]), np.array(limits[1]))
             for part, limits in profile.items()}
    kernel = np.ones((5, 5), np.uint8)
    shirt = cv2.morphologyEx(masks["upper"], cv2.MORPH_OPEN, kernel)
    shirt = cv2.morphologyEx(shirt, cv2.MORPH_CLOSE, kernel)
    count, _, stats, _ = cv2.connectedComponentsWithStats(shirt)
    height, width = image.shape[:2]
    found = []
    for x, y, w, h, area in stats[1:count].tolist():
        # too small, too large (a wall) or the wrong shape for a shirt
        if (area < 250 or area > 0.25 * width * height
                or not 0.6 <= h / w <= 2.8 or area < 0.45 * w * h):
            continue
        below = masks.get("lower")
        if below is None:
            continue
        legs = below[y + h:y + h + int(0.6 * h), x + w // 6:x + w - w // 6]
        if legs.size and legs.mean() / 255 >= 0.40:
            found.append((x, y, x + w, min(y + int(2.2 * h), height)))
    return found


def belongs_to(shirt_box, face_box):
    """True if this shirt sits just below this face."""
    left, top, right, bottom = face_box
    size = bottom - top
    return (shirt_box[0] <= (left + right) / 2 <= shirt_box[2]
            and -0.5 * size <= shirt_box[1] - bottom <= 1.5 * size)


def _sample_pixels(image, faces):
    """HSV pixels of shirt and trousers from one calibration photo."""
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    if len(faces) == 1:
        crops = {p: _region(hsv, faces[0].box, p) for p in REGIONS}
        return {p: c.reshape(-1, 3) for p, c in crops.items() if c is not None}
    # No usable face: expect a full-body photo on a plain white background
    border = np.concatenate([hsv[:, 0], hsv[:, -1]])
    if np.median(border[:, 1]) > 30 or np.median(border[:, 2]) < 200:
        return {}
    mask = ((hsv[:, :, 1] > 18) | (hsv[:, :, 2] < 225)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return {}
    person = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = stats[person, :4]
    samples = {}
    for part, (start, end) in {"upper": (0.20, 0.42),
                               "lower": (0.60, 0.85)}.items():
        rows = slice(y + int(start * h), y + int(end * h))
        inside = labels[rows, x:x + w] == person
        samples[part] = hsv[rows, x:x + w][inside]
    return samples


def _colour_range(pixels):
    low, middle, high = np.percentile(pixels, [10, 50, 90], axis=0)
    if middle[2] < 70:       # very dark cloth: hue and saturation are noise
        return [[0, 0, 0], [179, 255, int(min(high[2] + 30, 255))]]
    lo = low - [4, 10, 60]
    hi = high + [6, 30, 0]
    hi[2] = 255
    return [np.clip(lo, 0, 255).astype(int).tolist(),
            np.clip(hi, 0, [179, 255, 255]).astype(int).tolist()]


def calibrate(photos):
    """photos: list of (bgr_image, faces).

    Returns (colour profile or None, number of photos used).
    """
    collected, used = {"upper": [], "lower": []}, 0
    for image, faces in photos:
        samples = _sample_pixels(image, faces)
        used += bool(samples)
        for part, pixels in samples.items():
            if len(pixels):
                collected[part].append(pixels)
    # both are needed: the uniform is shirt AND trousers
    if not collected["upper"] or not collected["lower"]:
        return None, 0
    profile = {part: _colour_range(np.concatenate(found))
               for part, found in collected.items()}
    return profile, used
