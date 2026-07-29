"""Blueprint-driven paper assembly. Selects from the bank; never invents.

The eligibility rule is the whole point and is enforced in SQL, not in a
comment: a question reaches a generated paper only if it parsed cleanly, has an
answer, and that answer is verified. Everything else stays in the review queue.
"""
import argparse
import json
import os
import random
import sqlite3
from collections import Counter

import yaml
from jinja2 import Template

ELIGIBLE = """
SELECT q.id, q.stem, q.subject, q.difficulty, q.answer_index, q.source_number,
       q.page, q.has_figure
FROM question q
WHERE q.status='approved' AND q.answer_verified=1 AND q.answer_index IS NOT NULL
"""


def load_pool(con, allow_figures=True):
    rows = [dict(r) for r in con.execute(ELIGIBLE)]
    for r in rows:
        r["options"] = [x["text"] for x in con.execute(
            "SELECT text FROM option WHERE question_id=? ORDER BY idx", (r["id"],))]
        r["topics"] = [x["value"] for x in con.execute(
            "SELECT t.value FROM question_tag qt JOIN tag t ON t.id=qt.tag_id"
            " WHERE qt.question_id=? AND t.facet='topic'", (r["id"],))]
        r["assets"] = [dict(x) for x in con.execute(
            "SELECT id, path FROM asset WHERE question_id=?", (r["id"],))]
    rows = [r for r in rows if len(r["options"]) == 4]
    if not allow_figures:
        rows = [r for r in rows if not r["has_figure"]]
    return rows


def select(pool, blueprint, seed=None):
    """Greedy constrained sampling with retry - the design doc's phase-5 rule.

    Deliberately not an ILP. Greedy-with-retry covers real blueprints, and when
    it cannot, it says so instead of silently returning a short paper.
    """
    rng = random.Random(seed)
    total = blueprint.get("total", 20)
    max_per_topic = blueprint.get("max_per_topic")
    subj_quota = {c["subject"]: c["count"] for c in blueprint.get("constraints", [])
                  if "subject" in c and "count" in c}
    diff_mix = next((c["difficulty"] for c in blueprint.get("constraints", [])
                     if "difficulty" in c), None)

    for attempt in range(200):
        rng.shuffle(pool)
        chosen, topic_n, subj_n = [], Counter(), Counter()
        diff_target = {}
        if diff_mix:
            diff_target = {k: int(round(v * total)) for k, v in diff_mix.items()}
        diff_n = Counter()

        for q in pool:
            if len(chosen) >= total:
                break
            s = q["subject"] or "Unknown"
            if subj_quota and subj_n[s] >= subj_quota.get(s, 0):
                continue
            # 'Unclassified' is the absence of a topic, not a topic. Counting it
            # against the cap silently starves whole subjects out of the paper -
            # which is exactly what happened the first time this ran.
            capped = [t for t in q["topics"] if t != "Unclassified"]
            if max_per_topic and any(topic_n[t] >= max_per_topic for t in capped):
                continue
            if diff_target:
                d = q["difficulty"]
                if diff_n[d] >= diff_target.get(d, 0) and sum(diff_n.values()) < total:
                    # Only skip while some other bucket still has room.
                    if any(diff_n[k] < v for k, v in diff_target.items() if k != d):
                        continue
            chosen.append(q)
            subj_n[s] += 1
            diff_n[q["difficulty"]] += 1
            for t in q["topics"]:
                topic_n[t] += 1

        ok = len(chosen) == total
        if subj_quota:
            ok = ok and all(subj_n[k] == v for k, v in subj_quota.items())
        if ok:
            return chosen, {"attempts": attempt + 1, "subjects": dict(subj_n),
                            "difficulty": dict(diff_n)}
    return chosen, {"attempts": 200, "incomplete": True,
                    "subjects": dict(subj_n), "difficulty": dict(diff_n),
                    "requested": total, "got": len(chosen)}


TEMPLATE = Template("""<!doctype html><html><head><meta charset="utf-8">
<style>
@page { size: A4; margin: 14mm 12mm 16mm 12mm;
  @bottom-center { content: "{{ paper.footer }}  |  Page " counter(page); font: 9pt Georgia; color:#555; } }
body { font-family: Georgia, 'Times New Roman', serif; font-size: 11.5pt; color:#111; }
.head { text-align:center; border-bottom:2px solid #111; padding-bottom:6px; margin-bottom:10px; }
.head h1 { font-size:15pt; margin:0 0 2px; letter-spacing:.4px; }
.head .sub { font-size:10pt; color:#333; }
.meta { display:flex; justify-content:space-between; font-size:10pt; margin:6px 0 12px; }
.section { margin:14px 0 8px; text-align:center; font-weight:bold; letter-spacing:2px;
  font-size:11pt; color:#222; }
.section:before, .section:after { content:" ... "; color:#999; }
.q { break-inside: avoid; margin-bottom:9px; }
.q .stem { display:block; }
.q .n { font-weight:bold; margin-right:5px; }
.opts { display:flex; margin-top:2px; }
.opts .o { flex:1 1 25%; font-size:11pt; }
.opts .m { font-family:'DejaVu Sans', sans-serif; margin-right:3px; }
img.fig { height:2.6em; vertical-align:middle; margin:0 4px; }
.keyhead { font-size:14pt; text-align:center; font-weight:bold; margin-bottom:8px; }
.key { display:flex; flex-wrap:wrap; }
.key div { width:12.5%; font-size:10.5pt; padding:2px 0; }
</style></head><body>
<div class="head">
  <h1>{{ paper.title }}</h1>
  <div class="sub">{{ paper.subtitle }}</div>
</div>
<div class="meta"><span>Std: {{ paper.grade }}</span>
  <span>Total Questions: {{ questions|length }}</span>
  <span>Time: {{ paper.time }}</span></div>
{% set ns = namespace(cur='') %}
{% for q in questions %}
  {% if q.subject != ns.cur %}<div class="section">{{ q.subject }}</div>{% set ns.cur = q.subject %}{% endif %}
  <div class="q">
    <span class="stem"><span class="n">{{ loop.index }}.</span>{{ q.html_stem }}</span>
    <div class="opts">
      {% for o in q.options %}<div class="o"><span class="m">{{ markers[loop.index0] }}</span>{{ o }}</div>{% endfor %}
    </div>
  </div>
{% endfor %}
</body></html>""")

KEY_TEMPLATE = Template("""<!doctype html><html><head><meta charset="utf-8">
<style>@page{size:A4;margin:16mm;} body{font-family:Georgia,serif;}
.keyhead{font-size:15pt;text-align:center;font-weight:bold;margin-bottom:14px;}
.key{display:flex;flex-wrap:wrap;} .key div{width:12.5%;font-size:11pt;padding:3px 0;}
.src{margin-top:18px;font-size:9pt;color:#555;}</style></head><body>
<div class="keyhead">{{ paper.title }} - Answer Key</div>
<div class="key">
{% for q in questions %}<div><b>{{ loop.index }}.</b> {{ markers[q.answer_index] }}</div>{% endfor %}
</div>
<div class="src">Every answer above was read from the source book's own OMR answer
sheet and passed the verification gate. Questions whose answer could not be
confirmed were excluded from this paper.</div>
</body></html>""")

MARKERS = ["①", "②", "③", "④"]


def render(questions, blueprint, out_pdf, key_pdf, assets_root="."):
    from weasyprint import HTML
    order = {"Maths": 0, "Intelligence": 1, "Science": 2}
    questions = sorted(questions, key=lambda q: order.get(q["subject"], 9))

    for q in questions:
        stem = q["stem"]
        for a in q["assets"]:
            p = os.path.abspath(os.path.join(assets_root, a["path"]))
            stem = stem.replace(f"[[FIG:{a['id']}]]", f'<img class="fig" src="file://{p}">')
        q["html_stem"] = stem

    paper = {
        "title": blueprint.get("name", "Practice Paper"),
        "subtitle": blueprint.get("subtitle", "Maths, Intelligence & Science"),
        "grade": blueprint.get("grade", 1),
        "time": f"{blueprint.get('duration_min', 60)} min",
        "footer": blueprint.get("footer", "Generated practice paper"),
    }
    HTML(string=TEMPLATE.render(paper=paper, questions=questions, markers=MARKERS)) \
        .write_pdf(out_pdf)
    HTML(string=KEY_TEMPLATE.render(paper=paper, questions=questions, markers=MARKERS)) \
        .write_pdf(key_pdf)
    return questions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("blueprint")
    ap.add_argument("--db", default="questions.db")
    ap.add_argument("--out", default="out/paper.pdf")
    ap.add_argument("--key", default="out/answer_key.pdf")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()

    bp = yaml.safe_load(open(a.blueprint))
    con = sqlite3.connect(a.db)
    con.row_factory = sqlite3.Row
    pool = load_pool(con, allow_figures=bp.get("figures_allowed", True))
    print(f"eligible pool: {len(pool)} questions")

    chosen, report = select(pool, bp, seed=a.seed)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    chosen = render(chosen, bp, a.out, a.key)

    cur = con.execute("INSERT INTO paper(name, blueprint) VALUES(?,?)",
                      (bp.get("name"), json.dumps(bp)))
    pid = cur.lastrowid
    for i, q in enumerate(chosen):
        con.execute("INSERT INTO paper_question(paper_id,question_id,position)"
                    " VALUES(?,?,?)", (pid, q["id"], i))
    con.commit()
    print(json.dumps({"selected": len(chosen), **report}, indent=2))


if __name__ == "__main__":
    main()
