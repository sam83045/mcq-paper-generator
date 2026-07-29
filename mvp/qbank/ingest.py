"""End-to-end ingest: PDF -> pages -> OCR -> questions -> figures -> SQLite.

Run:  python -m qbank.ingest sample.pdf --db questions.db --engine paddle
"""
import argparse
import json
import os
import re
import sys
import time

import fitz

from .ocr import get_engine
from .segment import parse_page, validate_sequence
from .figures import find_figures
from .tag import tag_question, difficulty_score, difficulty_from_scores
from .answerkey import read_answer_sheet
from . import db as dbm
from .normalize import clean

HEADER_GRADE = re.compile(r"Std\.?\s*[:.]?\s*(\d)\s*(?:st|nd|rd|th)?", re.I)
HEADER_PAPER = re.compile(r"(Practice\s+Paper\s*[-–]?\s*\d+)", re.I)
HEADER_MEDIUM = re.compile(r"\b(English|Marathi|Hindi|Semi[- ]English)\b", re.I)


def rasterize(pdf_path, out_dir, dpi=300):
    os.makedirs(out_dir, exist_ok=True)
    doc = fitz.open(pdf_path)
    paths = []
    for i, page in enumerate(doc):
        p = os.path.join(out_dir, f"p{i:02d}.png")
        if not os.path.exists(p):
            page.get_pixmap(dpi=dpi).save(p)
        paths.append(p)
    return paths


def run(pdf_path, db_path="questions.db", engine_name="paddle",
        work="work", dpi=300, limit_pages=None):
    t0 = time.time()
    pages_dir = os.path.join(work, "pages")
    assets_dir = os.path.join(work, "assets")
    page_paths = rasterize(pdf_path, pages_dir, dpi)
    if limit_pages:
        page_paths = page_paths[:limit_pages]

    engine = get_engine(engine_name)
    con = dbm.connect(db_path)

    meta = {"grade": None, "paper_name": None, "medium": None}
    all_q, per_page_boxes, subject = [], {}, None
    answer_key, key_page, last_num = {}, None, None

    for i, pp in enumerate(page_paths):
        # Page classification before parsing: an OMR answer sheet must never be
        # read as questions. Detecting it is also how we get a verified key.
        rows = read_answer_sheet(pp, want_sheet=-1)
        if len(rows) == 100:
            key_page = i
            answer_key = {r.index: r for r in rows}
            resolved = sum(1 for r in rows if r.answer is not None)
            print(f"  page {i}: OMR answer sheet -> {resolved}/100 answers resolved",
                  file=sys.stderr)
            continue

        boxes = engine.read(pp)
        per_page_boxes[i] = boxes
        page_text = clean(" ".join(b.text for b in boxes[:40]))

        if meta["grade"] is None:
            m = HEADER_GRADE.search(page_text)
            if m:
                meta["grade"] = int(m.group(1))
        if meta["paper_name"] is None:
            m = HEADER_PAPER.search(page_text)
            if m:
                meta["paper_name"] = m.group(1)
        if meta["medium"] is None:
            m = HEADER_MEDIUM.search(page_text)
            if m:
                meta["medium"] = m.group(1).title()

        qs, subject, last_num = parse_page(boxes, i, subject_hint=subject,
                                           last_num=last_num)
        find_figures(pp, boxes, qs, assets_dir)
        all_q.extend(qs)
        print(f"  page {i}: {len(boxes):4d} boxes -> {len(qs):3d} questions"
              f" ({sum(1 for q in qs if q.ok)} clean), subject={subject}",
              file=sys.stderr)

    gaps = validate_sequence(all_q)

    cur = con.execute(
        """INSERT INTO source_document(filename,title,board,grade,medium,paper_name,page_count)
           VALUES(?,?,?,?,?,?,?)""",
        (os.path.basename(pdf_path), meta["paper_name"], "MSBSHSE",
         meta["grade"], meta["medium"], meta["paper_name"], len(page_paths)))
    source_id = cur.lastrowid

    n = len(all_q)
    answered = 0
    # Difficulty is assigned corpus-relative, so it needs every score first.
    scores = [difficulty_score(q, idx / max(1, n - 1)) for idx, q in enumerate(all_q)]
    difficulties = difficulty_from_scores(scores)

    for idx, q in enumerate(all_q):
        tags = tag_question(q, position_ratio=idx / max(1, n - 1), grade=meta["grade"],
                            difficulty=difficulties[idx])
        qid = dbm.insert_question(con, source_id, q, tags, ocr_conf=None)

        # Join the OMR key on question number. The gate from the design doc:
        # an answer only counts as verified if the question itself parsed
        # cleanly AND the bubble was unambiguous. Otherwise the number we
        # joined on may not be the question we think it is.
        kr = answer_key.get(q.number)
        if kr is not None and kr.answer is not None:
            verified = 1 if (q.ok and kr.margin >= 0.25) else 0
            con.execute(
                "UPDATE question SET answer_index=?, answer_source='key_page',"
                " answer_verified=?, status=? WHERE id=?",
                (kr.answer, verified,
                 "approved" if (verified and q.ok) else "raw", qid))
            answered += 1
    con.commit()

    clean_n = sum(1 for q in all_q if q.ok)
    figs = sum(len(q.figures) for q in all_q)
    approved = con.execute("SELECT COUNT(*) c FROM question WHERE status='approved'"
                           " AND source_id=?", (source_id,)).fetchone()["c"]
    stats = {
        "pages": len(page_paths),
        "answer_key_page": key_page,
        "answers_from_key": answered,
        "questions_found": n,
        "questions_clean": clean_n,
        "questions_flagged": n - clean_n,
        "clean_rate": round(clean_n / n, 3) if n else 0,
        "approved_for_generation": approved,
        "figures_cropped": figs,
        "numbering_gaps": gaps,
        "meta": meta,
        "engine": engine.name,
        "seconds": round(time.time() - t0, 1),
    }
    print(json.dumps(stats, indent=2))
    with open(os.path.join(work, "ingest_report.json"), "w") as f:
        json.dump(stats, f, indent=2)
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--db", default="questions.db")
    ap.add_argument("--engine", default=os.environ.get("QBANK_OCR", "paddle"))
    ap.add_argument("--work", default="work")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--pages", type=int, default=None)
    a = ap.parse_args()
    run(a.pdf, a.db, a.engine, a.work, a.dpi, a.pages)
