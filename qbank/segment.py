"""Rules-first segmentation: OCR boxes -> lines -> question blocks -> fields.

The blueprint's claim is that regex handles the bulk and the LLM only sees
what fails validation. This module is where that claim gets tested. Every
question it emits carries a `flags` list; anything with flags is what you'd
route to Qwen3 (or to a human) rather than trusting.
"""
import re
import statistics
from dataclasses import dataclass, field
from typing import List, Optional

from .normalize import clean, MARKERS, marker_positions
from .ocr import TextBox


def strip_marker_chars(text: str) -> str:
    """Remove option markers and their common OCR corruptions from a stem."""
    for m in MARKERS:
        text = text.replace(m, " ")
    text = re.sub(r"\s*(?:@\)|\(\w\)|®|©)\s*", " ", text)
    return re.sub(r"\s+", " ", text).strip()

# A question starts at a line-leading "12." or "12)"
Q_START = re.compile(r"^\s*(\d{1,3})\s*[.)]\s*")
# Section header dividers look like "...... Maths ......". Requires 2+ dots
# on at least ONE side (not necessarily both) - PP-OCRv6 was observed
# dropping the leading dot-run as its own near-empty text box, which a
# both-sides requirement would silently miss (subject tracking would just
# never update). Still requires real dots adjacent to the word on the
# matching side, so a bare mention of "Science" in ordinary text won't
# false-positive as a section break.
SECTION = re.compile(
    r"\.{2,}\s*(Maths|Mathematics|Intelligence|Science|Reasoning|English)\s*\.{2,}"
    r"|\.{2,}\s*(Maths|Mathematics|Intelligence|Science|Reasoning|English)\b"
    r"|\b(Maths|Mathematics|Intelligence|Science|Reasoning|English)\s*\.{2,}",
    re.I)
FOOTER = re.compile(
    r"(STD\.?\s*[:.]|Practice\s+Paper|Page\s+\d+|^\d{1,2}$|\.\s*\(\s*\d{1,3}\s*\)\s*\.)",
    re.I)


@dataclass
class Line:
    boxes: List[TextBox]

    @property
    def text(self):
        return clean(" ".join(b.text for b in sorted(self.boxes, key=lambda b: b.x0)))

    @property
    def y0(self): return min(b.y0 for b in self.boxes)

    @property
    def y1(self): return max(b.y1 for b in self.boxes)

    @property
    def x0(self): return min(b.x0 for b in self.boxes)

    @property
    def x1(self): return max(b.x1 for b in self.boxes)


@dataclass
class Question:
    number: int
    stem: str
    options: List[str]
    page: int
    subject: Optional[str] = None
    y0: float = 0
    y1: float = 0
    x0: float = 0
    x1: float = 0
    flags: List[str] = field(default_factory=list)
    figures: List[dict] = field(default_factory=list)
    raw: str = ""
    split_method: str = "marker"

    @property
    def ok(self):
        return not self.flags


def group_lines(boxes: List[TextBox], tol_ratio: float = 0.6) -> List[Line]:
    """Cluster boxes into visual lines by vertical overlap.

    Tolerance is derived from the median glyph height rather than hardcoded,
    so this survives a change of scan DPI.
    """
    if not boxes:
        return []
    med_h = statistics.median([b.h for b in boxes]) or 10
    tol = med_h * tol_ratio
    lines: List[List[TextBox]] = []
    for b in sorted(boxes, key=lambda b: b.cy):
        placed = False
        for ln in lines:
            if abs(statistics.median([x.cy for x in ln]) - b.cy) <= tol:
                ln.append(b)
                placed = True
                break
        if not placed:
            lines.append([b])
    out = [Line(ln) for ln in lines]
    return sorted(out, key=lambda l: l.y0)


def split_options(text: str):
    """Split a blob on canonical markers into (stem, [opt1..optN]).

    Requires markers to appear in ascending order; an out-of-order marker means
    OCR invented one, so we cut at the point it breaks.
    """
    pos = marker_positions(text)
    if not pos:
        return text.strip(), []
    kept, expect = [], 1
    for idx, ordinal in pos:
        if ordinal == expect:
            kept.append((idx, ordinal))
            expect += 1
    if not kept:
        return text.strip(), []
    stem = text[: kept[0][0]].strip()
    opts = []
    for i, (idx, _) in enumerate(kept):
        end = kept[i + 1][0] if i + 1 < len(kept) else len(text)
        opts.append(text[idx + 1: end].strip(" .;,"))
    return stem, opts


def detect_option_columns(lines: List[Line], min_evidence: int = 2):
    """Find the x-position of the four option columns, page-wide.

    The decisive observation from this corpus: OCR drops circled markers
    unpredictably (Q17 lost two of four), but the *columns* those options sit
    in are rigidly consistent down the whole page - roughly 310 / 760 / 1230 /
    1700 px at 300 DPI. Geometry is the stable signal; the glyph is not.

    So we learn the column x-positions from the markers OCR *did* read, then
    use those positions to recover the options whose markers it dropped.

    min_evidence was 3 originally; lowered to 2 after PaddleOCR/PP-OCRv6
    showed a steep marker-survival drop-off toward the later columns (a
    page measured at ①=15, ②=4, ③=2, ④=1 occurrences) - 3 was too strict
    a floor for an engine that unevenly degrades by column position, not
    just uniformly at random. Interpolation below now works from as few as
    2 known columns for the same reason: requiring 3 real anchors meant a
    single further-degraded page lost column recovery entirely, for every
    question on it at once, rather than just the options nearest the weak
    column.
    """
    seen = {1: [], 2: [], 3: [], 4: []}
    for ln in lines:
        for b in ln.boxes:
            t = clean(b.text)
            if t and t[0] in MARKERS:
                seen[MARKERS.index(t[0]) + 1].append(b.x0)
    cols = {}
    for k, xs in seen.items():
        if len(xs) >= min_evidence:
            cols[k] = statistics.median(xs)
    if len(cols) < 2:
        return None
    # Interpolate any column we never saw, using the regular pitch computed
    # from whichever known columns we do have (2, 3, or all 4).
    known = sorted(cols.items())
    if len(cols) < 4:
        ks = [k for k, _ in known]
        pitch = statistics.median(
            [(cols[b] - cols[a]) / (b - a) for a, b in zip(ks, ks[1:])])
        for k in (1, 2, 3, 4):
            if k not in cols:
                ref = ks[0]
                cols[k] = cols[ref] + pitch * (k - ref)
    return [cols[k] for k in (1, 2, 3, 4)]


def split_options_by_columns(lines: List[Line], cols, stem_line: Line = None):
    """Assign boxes on the option row(s) to columns and read off four options."""
    if not cols:
        return None, []
    pitch = statistics.median([b - a for a, b in zip(cols, cols[1:])])
    tol = pitch * 0.45

    opt_lines = []
    for ln in lines:
        if stem_line is not None and ln is stem_line:
            continue
        hits = set()
        for b in ln.boxes:
            for ci, cx in enumerate(cols):
                if abs(b.x0 - cx) <= tol:
                    hits.add(ci)
        if len(hits) >= 2:
            opt_lines.append(ln)
    if not opt_lines:
        return None, []

    buckets = {0: [], 1: [], 2: [], 3: []}
    for ln in opt_lines:
        for b in sorted(ln.boxes, key=lambda b: b.x0):
            ci = min(range(4), key=lambda i: abs(b.x0 - cols[i]))
            # A box far left of column 1 is stem spillover, not an option.
            if b.x0 < cols[0] - tol:
                continue
            buckets[ci].append(b)

    out = []
    for i in range(4):
        txt = clean(" ".join(b.text for b in sorted(buckets[i], key=lambda b: (b.y0, b.x0))))
        # Trailing-marker cleanup is deliberately NOT done here - clean_option()
        # applies it uniformly to every splitter's output. Doing it in both
        # places is what silently turned the answer '7 + 2' into '7 +'.
        out.append(_strip_leading_marker(txt, i + 1))
    return out, opt_lines


def _stem_from(block, opt_lines) -> str:
    """Stem = the head of the first line plus every later line that is not an
    option row (continuation lines of a wrapped question)."""
    parts = [block["head"]]
    optset = {id(l) for l in opt_lines}
    for ln in block["lines"][1:]:
        if id(ln) in optset:
            continue
        t = ln.text
        if marker_positions(t):        # an option row the column pass missed
            continue
        parts.append(t)
    return strip_marker_chars(clean(" ".join(p for p in parts if p)))


def clean_option(text: str, idx: int) -> str:
    """Final scrub applied to every option, whichever splitter produced it.

    Two artifacts show up constantly and neither is ever legitimate content:

      * The option's own marker stranded at the end ('Brinjal ②'). OCR emits
        the marker as its own box, and when that box's baseline sits a pixel
        lower than the word's, it sorts after the text.
      * The next option's marker bleeding in as a bare digit ('28 3', '29. 4').

    A circled marker is never part of an answer, so they are stripped
    unconditionally; a bare trailing digit is only stripped when it equals the
    ordinal it would have to be - '31' as an answer must survive.
    """
    for m in MARKERS:
        text = text.replace(m, " ")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^[)\]}~*.,;:'\"]+\s*", "", text)
    # Page furniture that drifted into the rightmost column.
    text = re.sub(r"\s*\.*\s*\(\s*\d{1,3}\s*\)\s*\.*\s*$", "", text)
    # Strip a stray trailing ordinal. Two cases, both observed repeatedly:
    #   idx+1 - the option's OWN marker, read as a bare digit and sorted after
    #           the text ('43 3', '79 2', '47. 4') because the marker's box
    #           baseline sits a pixel below the word's.
    #   idx+2 - the NEXT option's marker bleeding into this column ('28 3').
    # Guarded two ways: a separator must precede it, and arithmetic answers are
    # exempt so '7 + 2' never becomes '7 +'.
    if not re.search(r"[+\-x/=]\s*\d+\s*$", text):
        for ordinal in (idx + 1, idx + 2):
            if ordinal <= 4:
                text = re.sub(rf"(?<=\S)[\s.]+{ordinal}\s*$", "", text)
    text = re.sub(r"^\(?\d\)\s*", "", text)
    return text.strip(" .;,")


def _strip_leading_marker(text: str, ordinal: int) -> str:
    """Remove the option marker, whether it survived OCR or came back as junk."""
    text = text.strip()
    if text and text[0] in MARKERS:
        text = text[1:]
    else:
        # OCR often renders the circled digit as the bare digit, or as noise
        # like 'n' / '@)' / '(3)' sitting alone before the real answer.
        text = re.sub(rf"^\(?{ordinal}\)?[\s.)]+(?=\S)", "", text)
        text = re.sub(r"^(?:[@©®]\)?|[a-z])\s+(?=\S)", "", text)
    # Leading punctuation left behind by a half-recognised marker: ')Pen', '~28'
    text = re.sub(r"^[)\]}~*.,;:'\"]+\s*", "", text)
    return text.strip(" .;,")


def split_options_by_gaps(lines: List[Line], stem_cut_y: float = None):
    """Geometry fallback: recover options from column layout, ignoring glyphs.

    Discovered while testing Tesseract, and it is the more robust method even
    with good OCR. In this book the four options are laid out as four columns
    on one line. That spatial fact is stable; the circled-digit glyph is not.
    So: split each candidate line wherever the horizontal gap between adjacent
    words is far larger than a normal word space. Exactly four segments means
    we found the option row without ever having read a marker.
    """
    best = None
    for ln in lines:
        bs = sorted(ln.boxes, key=lambda b: b.x0)
        if len(bs) < 4:
            continue
        gaps = [bs[i + 1].x0 - bs[i].x1 for i in range(len(bs) - 1)]
        if not gaps:
            continue
        med_h = statistics.median([b.h for b in bs]) or 10
        # A word space is well under one glyph height; a column break is many.
        cut = max(med_h * 1.1, statistics.median([g for g in gaps if g > 0] or [0]) * 2.2)
        segs, cur = [], [bs[0]]
        for i, g in enumerate(gaps):
            if g >= cut:
                segs.append(cur)
                cur = [bs[i + 1]]
            else:
                cur.append(bs[i + 1])
        segs.append(cur)
        if len(segs) == 4:
            texts = [clean(" ".join(b.text for b in s)) for s in segs]
            texts = [re.sub(r"^[^\w\d]*", "", t).strip(" .;,") for t in texts]
            if all(texts):
                best = texts
                break
    return best


def parse_page(boxes: List[TextBox], page_no: int, subject_hint=None, last_num=None):
    """Return (questions, subject_at_end_of_page, last_question_number)."""
    lines = group_lines(boxes)
    cols = detect_option_columns(lines)
    subject = subject_hint
    blocks, cur = [], None

    for ln in lines:
        t = ln.text
        if not t:
            continue
        m_sec = SECTION.search(t)
        if m_sec:
            # Exactly one of the 3 alternatives fired, so exactly one group is set.
            subject = next(g for g in m_sec.groups() if g).title()
            if subject.lower() == "mathematics":
                subject = "Maths"
            continue
        if FOOTER.search(t) and not Q_START.match(t):
            continue
        m = Q_START.match(t)
        if m:
            num = int(m.group(1))
            # Sequence guard. OCR occasionally reads stray page furniture as a
            # question number ('672.' turned up mid-page in this sample). A real
            # next question is always a small step forward, never a leap.
            if last_num is not None and not (last_num < num <= last_num + 4):
                if cur:
                    cur["lines"].append(ln)
                continue
            if cur:
                blocks.append(cur)
            last_num = num
            cur = {"number": num, "lines": [ln],
                   "subject": subject, "head": t[m.end():]}
        elif cur:
            cur["lines"].append(ln)
    if cur:
        blocks.append(cur)

    questions = []
    for b in blocks:
        body = b["head"] + " " + " ".join(l.text for l in b["lines"][1:])
        body = re.sub(r"\s+", " ", body).strip()
        stem, opts = split_options(body)
        method = "marker"
        if len(opts) != 4 or any(not o for o in opts):
            geo, opt_lines = split_options_by_columns(
                b["lines"], cols, stem_line=b["lines"][0])
            if geo and sum(1 for g in geo if g) >= 3:
                opts, method = geo, "columns"
                # The stem is every line before the options, not just the first.
                # Taking only the head silently truncated two-line stems -
                # 'Which of the following is the' lost 'greatest number in the
                # above series', which reads as a complete question and is not.
                stem = _stem_from(b, opt_lines)
            else:
                gaps = split_options_by_gaps(b["lines"])
                if gaps:
                    opts, method = gaps, "gaps"
                    stem = _stem_from(b, [])
        q = Question(
            number=b["number"], stem=stem, options=opts, page=page_no,
            subject=b["subject"],
            y0=min(l.y0 for l in b["lines"]), y1=max(l.y1 for l in b["lines"]),
            x0=min(l.x0 for l in b["lines"]), x1=max(l.x1 for l in b["lines"]),
            raw=body,
        )
        opts = [clean_option(o, i) for i, o in enumerate(opts)]
        q.options = opts
        q.split_method = method
        if len(opts) != 4:
            q.flags.append(f"expected 4 options, found {len(opts)}")
        if not stem:
            q.flags.append("empty stem")
        elif len(stem.split()) < 3 and not re.search(r"\d", stem):
            # 'how much?' survived every structural check while missing the
            # arithmetic that made it a question. A stem too short to be a
            # question is a parse failure, not a terse question.
            q.flags.append(f"stem too short to be a question: {stem!r}")
        if any(not o for o in opts):
            q.flags.append("blank option")
        questions.append(q)

    return questions, subject, last_num


def validate_sequence(questions: List[Question]):
    """Question numbers must increase by exactly 1 across the whole paper.

    A gap means a question was missed entirely - the failure mode that is
    invisible if you only look at the questions you did extract.
    """
    issues = []
    for prev, nxt in zip(questions, questions[1:]):
        if nxt.number != prev.number + 1:
            issues.append((prev.number, nxt.number))
            nxt.flags.append(f"number jumps from {prev.number}")
            # Flag the PRECEDING question too. When a question start is missed,
            # its text does not vanish - it is swallowed by the question above,
            # which then looks perfectly well-formed while carrying someone
            # else's options. Observed on Q3 of the sample, which absorbed all
            # of the undetected Q4 and still passed every structural check.
            prev.flags.append(f"question {prev.number + 1} missing; may have merged here")
    return issues
