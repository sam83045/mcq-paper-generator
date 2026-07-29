"""Score the pipeline against hand-transcribed ground truth.

Measures the two things that actually matter and are easy to conflate:

  RECALL     - of the questions really on the page, how many did we find?
  PRECISION  - of the questions we marked 'approved' and would therefore put
               into a generated paper, how many are actually correct?

Precision on the approved subset is the number to care about. A pipeline that
extracts everything but approves garbage is worse than one that extracts half
and knows which half it got right.
"""
import json
import re
import sqlite3
import sys


def norm(s):
    s = (s or "").lower()
    s = s.replace("o'", "o").replace("'", "")
    s = re.sub(r"[^a-z0-9+]+", "", s)
    return s


def main(db_path, gt_path):
    gt = json.load(open(gt_path))["questions"]
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row

    got = {}
    for r in con.execute("SELECT id, source_number, stem, status, answer_index,"
                         " answer_verified, has_figure FROM question"):
        opts = [x[0] for x in con.execute(
            "SELECT text FROM option WHERE question_id=? ORDER BY idx", (r["id"],))]
        got[str(r["source_number"])] = {
            "stem": r["stem"], "options": opts, "status": r["status"],
            "answer": None if r["answer_index"] is None else r["answer_index"] + 1,
            "verified": r["answer_verified"], "has_figure": r["has_figure"],
        }

    found = [k for k in gt if k in got]
    missing = sorted((int(k) for k in gt if k not in got))

    opt_exact = opt_partial = ans_ok = 0
    approved = approved_exact = approved_ans_ok = 0
    fig_expected = fig_got = 0
    detail = []

    for k in sorted(found, key=int):
        g, o = gt[k], got[k]
        exact = ([norm(x) for x in g["options"]] == [norm(x) for x in o["options"]])
        hits = sum(1 for a, b in zip([norm(x) for x in g["options"]],
                                     [norm(x) for x in o["options"]]) if a == b)
        answer_ok = (o["answer"] == g["answer"])
        opt_exact += exact
        opt_partial += hits
        ans_ok += answer_ok
        if g.get("has_figure"):
            fig_expected += 1
            fig_got += bool(o["has_figure"])
        if o["status"] == "approved":
            approved += 1
            approved_exact += exact
            approved_ans_ok += answer_ok
        detail.append((int(k), o["status"], exact, hits, answer_ok))

    n = len(found)
    print(f"Ground truth questions      : {len(gt)}")
    print(f"Found by pipeline           : {n}  (recall {n/len(gt):.1%})")
    print(f"Missed entirely             : {missing}")
    print()
    print("--- ALL extracted questions ---")
    print(f"  all 4 options exact       : {opt_exact}/{n}  ({opt_exact/n:.1%})")
    print(f"  option-level accuracy     : {opt_partial}/{n*4}  ({opt_partial/(n*4):.1%})")
    print(f"  answer key correct        : {ans_ok}/{n}  ({ans_ok/n:.1%})")
    print()
    print("--- APPROVED subset (what would reach a generated paper) ---")
    print(f"  approved                  : {approved}")
    if approved:
        print(f"  all 4 options exact       : {approved_exact}/{approved}  ({approved_exact/approved:.1%})")
        print(f"  answer key correct        : {approved_ans_ok}/{approved}  ({approved_ans_ok/approved:.1%})")
    print()
    print(f"--- Figures ---\n  questions with a figure   : {fig_got}/{fig_expected} detected")
    print()
    print("--- per question ---")
    for num, status, exact, hits, aok in detail:
        mark = "OK " if exact else ("~  " if hits >= 3 else "XX ")
        print(f"  {mark} Q{num:3d} [{status:8}] options {hits}/4  answer {'ok' if aok else 'WRONG'}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "questions.db",
         sys.argv[2] if len(sys.argv) > 2 else "verify/ground_truth.json")
