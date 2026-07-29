"""Inline figure detection by negative space.

The premise from the design doc: a layout model trained on academic papers has
never seen a mid-sentence abacus, so instead of asking a model where the
figures are, we ask OCR where the *text* is and treat leftover ink as figure.

Pipeline: binarize -> subtract dilated text boxes -> morphological close so a
clock face's strokes merge into one blob -> connected components -> filter by
size/density -> assign to the question whose y-band it falls in -> anchor a
[[FIG:hash]] token at the right character offset in the question text.
"""
import hashlib
import os
from typing import List

import cv2
import numpy as np

from .ocr import TextBox
from .normalize import MARKERS


def _binarize(gray: np.ndarray) -> np.ndarray:
    """Ink = 255. Adaptive threshold handles the scan's gutter shadow."""
    blur = cv2.GaussianBlur(gray, (0, 0), sigmaX=25)
    flat = cv2.divide(gray, blur, scale=255)          # shadow / illumination removal
    bw = cv2.adaptiveThreshold(flat, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                               cv2.THRESH_BINARY_INV, 31, 15)
    return bw


def find_figures(image_path: str, boxes: List[TextBox], questions,
                 out_dir: str, min_area_px: int = 900,
                 pad: int = 6, dpi_scale: float = 1.0):
    """Detect non-text ink blobs and attach crops to the questions they sit in."""
    os.makedirs(out_dir, exist_ok=True)
    img = cv2.imread(image_path)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape
    ink = _binarize(gray)

    # Scale every threshold to the page's own text size, so this survives a
    # change of DPI. Without this the detector's biggest false positive is the
    # circled option markers themselves: when OCR fails to read a marker, the
    # glyph survives into the residual and looks exactly like a small figure.
    import statistics as _st
    med_h = _st.median([b.h for b in boxes]) if boxes else 40.0
    min_side = med_h * 1.15
    min_area_px = max(min_area_px, int((med_h * 1.3) ** 2))

    # Mask out everything OCR claimed as text, with a little slack so
    # antialiased glyph edges don't survive as speckle.
    text_mask = np.zeros((H, W), np.uint8)
    for b in boxes:
        x0, y0 = max(0, int(b.x0) - 3), max(0, int(b.y0) - 3)
        x1, y1 = min(W, int(b.x1) + 3), min(H, int(b.y1) + 3)
        text_mask[y0:y1, x0:x1] = 255

    residual = cv2.bitwise_and(ink, cv2.bitwise_not(text_mask))

    # Kill 1px speckle, then close so separate strokes of one drawing merge.
    residual = cv2.morphologyEx(residual, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    merged = cv2.morphologyEx(residual, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))

    n, labels, stats, cents = cv2.connectedComponentsWithStats(merged, 8)

    figures = []
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if area < min_area_px:
            continue
        if w < min_side or h < min_side:
            continue
        # A real figure is two-dimensional. A dropped marker or stray glyph is
        # roughly one text-line tall and no wider.
        if h < med_h * 1.4 and w < med_h * 1.4:
            continue
        if w > W * 0.92 and h < 25:          # page rule / underline
            continue
        if h > H * 0.85:                      # full-height scan artifact
            continue
        density = area / float(w * h)
        if density < 0.04:                    # stray sparse noise
            continue

        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        crop = img[y0:y1, x0:x1]
        digest = hashlib.sha1(crop.tobytes()).hexdigest()[:6]
        path = os.path.join(out_dir, f"{digest}.png")
        cv2.imwrite(path, crop)
        figures.append({"id": digest, "path": path,
                        "x0": int(x0), "y0": int(y0), "x1": int(x1), "y1": int(y1),
                        "area": int(area)})

    attach_to_questions(figures, questions)
    return figures


def attach_to_questions(figures, questions):
    """Assign each blob to the question whose vertical band contains it, then
    place a [[FIG:id]] token at the correct point in the text."""
    for f in figures:
        fy = (f["y0"] + f["y1"]) / 2
        best, best_d = None, None
        for q in questions:
            if q.y0 - 12 <= fy <= q.y1 + 12:
                d = 0
            else:
                d = min(abs(fy - q.y0), abs(fy - q.y1))
            if best_d is None or d < best_d:
                best, best_d = q, d
        if best is None or best_d > 60:
            continue
        best.figures.append(f)

    for q in questions:
        if not q.figures:
            continue
        q.figures.sort(key=lambda f: (f["y0"], f["x0"]))
        q.stem = _anchor(q, q.figures)


def _anchor(q, figs) -> str:
    """Insert figure tokens into the stem by horizontal position.

    In this corpus figures sit either to the left of the stem (the abacus in
    Q26) or embedded mid-sentence (the T/U blocks in Q14). Left-of-text is by
    far the common case, so that is the default; anything starting right of the
    stem's midpoint is appended instead.
    """
    stem = q.stem
    lead, trail = [], []
    mid = (q.x0 + q.x1) / 2
    for f in figs:
        (lead if f["x0"] < mid else trail).append(f"[[FIG:{f['id']}]]")
    return " ".join(lead + ([stem] if stem else []) + trail).strip()
