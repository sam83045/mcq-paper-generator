"""Read the book's own OMR answer sheet.

The back of this book carries a filled-bubble answer sheet per practice paper -
the highest-quality answer source available (design doc S4.4, source #1), and
far better than guessing from a child's tick marks.

Method is geometric, not learned, and the ordering matters:

  1. Hough-detect bubbles, keep those near the modal radius.
  2. Fit a regular lattice by peak-finding on the x and y histograms, then keep
     only peaks with a full population of bubbles. Naive chained clustering
     fails here - a fraction of a degree of scan skew smears adjacent columns
     into one blob (observed: all four of block 1's columns merging into a
     single 205-bubble cluster). Population-filtered peaks are immune to that.
  3. Decide 'filled' by comparing ink density *within* each group of four.
     Absolute thresholds break the moment scan exposure changes; the relative
     margin is stable and doubles as a confidence score.

Anything with a thin margin is left as None and routed to human review rather
than guessed - a wrong answer key is worse than a missing one.
"""
import cv2
import numpy as np
from dataclasses import dataclass
from typing import List, Optional

try:
    from scipy.signal import find_peaks
except ImportError:  # pragma: no cover
    find_peaks = None


@dataclass
class KeyRow:
    index: int                 # question number
    answer: Optional[int]      # 0-based option index, None = unresolved
    margin: float              # darkest minus runner-up; confidence proxy
    fills: List[float]


def _lattice(vals, size, min_dist, radius, min_pop):
    """Peak-find a regular grid axis, then keep only well-populated lines."""
    hist = np.zeros(size)
    for v in vals:
        hist[int(v)] += 1
    hist = np.convolve(hist, np.ones(9) / 9, mode="same")
    peaks, _ = find_peaks(hist, distance=int(min_dist), height=0.15)
    keep = [int(p) for p in peaks
            if int(np.sum(np.abs(vals - p) < radius)) >= min_pop]
    return keep


def read_answer_sheet(image_path: str, n_blocks: int = 4, rows_per_block: int = 25,
                      sheets: int = 2, want_sheet: int = -1,
                      fill_min: float = 0.40, margin_min: float = 0.15):
    img = cv2.imread(image_path)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = gray.shape

    circles = cv2.HoughCircles(cv2.medianBlur(gray, 5), cv2.HOUGH_GRADIENT,
                               dp=1, minDist=18, param1=100, param2=18,
                               minRadius=9, maxRadius=22)
    if circles is None or find_peaks is None:
        return []
    c = circles[0]
    r = float(np.median(c[:, 2]))
    c = c[(c[:, 2] > r * 0.75) & (c[:, 2] < r * 1.3)]

    want_cols, want_rows = n_blocks * 4, rows_per_block * sheets
    xs = _lattice(c[:, 0], W, r * 1.6, r, min_pop=max(10, want_rows // 2))
    ys = _lattice(c[:, 1], H, r * 1.6, r, min_pop=max(6, want_cols // 2))

    if len(xs) != want_cols or len(ys) != want_rows:
        return []

    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                cv2.THRESH_BINARY_INV, 51, 10)
    rr = int(r * 0.6)
    disc = np.zeros((2 * rr, 2 * rr), np.uint8)
    cv2.circle(disc, (rr, rr), rr, 255, -1)
    disc_n = max(1, int(np.sum(disc > 0)))

    def fill_at(cx, cy):
        x0, y0 = int(cx) - rr, int(cy) - rr
        if x0 < 0 or y0 < 0 or x0 + 2 * rr > W or y0 + 2 * rr > H:
            return 0.0
        patch = ink[y0:y0 + 2 * rr, x0:x0 + 2 * rr]
        return float(np.sum((patch > 0) & (disc > 0))) / disc_n

    row_start = (want_sheet % sheets) * rows_per_block
    target = ys[row_start:row_start + rows_per_block]

    out = []
    for bi in range(n_blocks):
        cols = xs[bi * 4:(bi + 1) * 4]
        for ri, cy in enumerate(target):
            fills = [fill_at(cx, cy) for cx in cols]
            order = sorted(range(4), key=lambda i: -fills[i])
            best, second = order[0], order[1]
            margin = fills[best] - fills[second]
            ok = fills[best] >= fill_min and margin >= margin_min
            out.append(KeyRow(bi * rows_per_block + ri + 1,
                              best if ok else None,
                              round(margin, 3), [round(f, 3) for f in fills]))
    out.sort(key=lambda k: k.index)
    return out


def overlay(image_path, rows, out_path, n_blocks=4, rows_per_block=25):
    """Draw the decision on the page so a human can spot-check it in one glance."""
    img = cv2.imread(image_path)
    for k in rows:
        txt = "?" if k.answer is None else str(k.answer + 1)
        col = (0, 0, 255) if k.answer is None else (0, 160, 0)
        bi, ri = (k.index - 1) // rows_per_block, (k.index - 1) % rows_per_block
        cv2.putText(img, txt, (60 + bi * 40, 300 + ri * 45),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, col, 3)
    cv2.imwrite(out_path, img)
