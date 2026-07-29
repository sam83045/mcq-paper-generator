# CLAUDE.md — offline question-paper engine

Read this before changing anything. It records why the code looks the way it
does, and the traps that cost real debugging time. Several obvious-looking
"improvements" here are things that were already tried and reverted.

---

## What this project is

Turn scanned Std-1 practice-paper books into a searchable question bank, then
generate **new** papers from it as PDFs. Runs 100% locally — no cloud APIs.

Three independent programs sharing one SQLite database:

```
papers/*.pdf ─► [ingest] ─► questions.db ─► [generate] ─► paper.pdf
                 (GPU)       + assets/      [webapp]   ─► browser
```

The split matters: ingest is offline/batch and may be slow; generate and the
webapp are pure DB queries and must stay fast and GPU-free.

**Repo layout, post-MVP:** `qbank/` (the pipeline itself) lives at the repo
root — promoted out of `mvp/` once the production platform started reusing
it. `app/` is that platform (FastAPI + Jinja2 + HTMX webapp, a background
worker, a `job` table for the GPU queue — see `docs/architecture.md`).
`mvp/` is now a **frozen historical record**: the original CLI-only slice,
exactly as measured, kept for reproducibility (see `mvp/FINDINGS.md` and
`mvp/README.md`). Don't add new platform features to `mvp/` — that's `app/`'s
job; everything in `mvp/` should still exactly reproduce its recorded
numbers if you re-run it.

Current state: **MVP measured (see `mvp/FINDINGS.md`); platform build
underway per `docs/architecture.md`** — phase 1 (job queue, worker,
dashboard) is done and tested.

## Target machine

ASUS TUF F15, **RTX 3050 Ti, 4 GB VRAM**, Windows. Ollama and anaconda3 already
installed. 4 GB is the binding constraint on every model choice:

- Never run two models at once. Pipeline them as separate passes.
- Batch size 1, always. Throughput comes from pipelining, not batching.
- Close Chrome during ingest — a browser holds 500 MB–1 GB of VRAM.
- Between stages, force-unload Ollama:
  `curl localhost:11434/api/generate -d '{"model":"qwen3:4b","keep_alive":0}'`

## Run

All commands run from the **repo root** — `qbank/` lives there now, not
inside `mvp/`. This reproduces the frozen MVP measurement:

```bash
pip install -r requirements.txt

python -m qbank.ingest mvp/sample.pdf --db mvp/questions.db --work mvp/work --engine rapidocr
python -m qbank.generate mvp/blueprints/std1_mixed_20.yaml --db mvp/questions.db \
       --out mvp/out/paper.pdf --key mvp/out/answer_key.pdf
python mvp/verify/score.py mvp/questions.db mvp/verify/ground_truth.json
```

`mvp/run_all.sh` chains all three (bash; on Windows run the commands directly
or use Git Bash — run it from the repo root, not from inside `mvp/`).
`generate.py` reads figure crops relative to its own cwd (`assets_root="."`),
so this only works when `generate.py` is invoked from the same directory
`ingest.py` was — i.e. the repo root, per the commands above.

For the actual platform (not the frozen MVP), run `app/webapp/` instead —
see `docs/architecture.md` §4a/§7 and `app/webapp/main.py` /
`app/webapp/worker.py` for the two processes you need running:

```bash
python -m app.webapp.worker              # background job worker (separate terminal)
uvicorn app.webapp.main:app --reload     # the dashboard, at http://127.0.0.1:8000
```

**Always re-run `verify/score.py` after touching `segment.py`.** It is the only
thing standing between you and a confident-looking regression. Current baseline,
do not regress it:

```
recall 96.2% | approved subset: 15/16 options exact, 16/16 answers correct
```

---

## Traps — read before editing

### `normalize.py` — NFKC destroys the option markers

`unicodedata.normalize("NFKC", "①")` returns `"1"`. NFKC eats exactly the
characters this pipeline depends on. Markers are swapped to private-use
sentinels *before* NFKC and restored after. Do not "simplify" this.

### `segment.py` — geometry is the primary signal, not the glyph

The four options sit in rigid columns (x ≈ 310 / 760 / 1230 / 1700 at 300 DPI).
OCR drops circled markers on ~15% of rows; the columns never move.
`detect_option_columns()` learns column x-positions from the markers that *did*
survive, then `split_options_by_columns()` recovers the rest.

Clean-parse rate by method, same pages, same OCR: **marker-only 7% → columns 60%
→ columns + `clean_option()` 80%.** If you're tempted to lean harder on marker
detection, that's the wrong direction.

### `segment.py` — trailing-digit stripping is guarded for a reason

`clean_option()` strips a stray trailing ordinal (the option's own marker, OCR'd
as a bare digit and sorted after its text: `'43 3'`, `'79 2'`, `'47. 4'`).

Two guards exist because both were bugs:
- Arithmetic answers are exempt — otherwise `'7 + 2'` becomes `'7 +'`.
- A separator must precede the digit — otherwise `'7+2'` becomes `'7+'`.

Do this cleanup **only in `clean_option()`**. An earlier duplicate of it inside
`split_options_by_columns()` fired first and silently corrupted answers.

### `segment.py` — a missed question corrupts its neighbour

When a question start isn't detected, its text doesn't vanish — it's absorbed by
the question above, which then passes every structural check while carrying
someone else's options. Observed on Q3/Q4 of the sample, and it was *approved*.
`validate_sequence()` therefore flags the question **before** a numbering gap as
well as after. Keep that.

### `figures.py` — thresholds must scale to text height, not DPI constants

The detector's biggest false positive is the circled option markers themselves:
when OCR drops a marker, the glyph survives into the residual ink and looks
exactly like a small figure. First run produced **232 "figures"** on 8 pages.
All size filters are expressed as multiples of the page's median text-box
height. Don't reintroduce pixel constants.

### `answerkey.py` — chained clustering fails on skew

Do not cluster bubbles by chaining nearby coordinates. A fraction of a degree of
scan skew smeared all four of block 1's columns into one 205-bubble blob. The
code fits a lattice via population-filtered peak detection instead. Also: decide
"filled" by comparing the four bubbles in a group — never an absolute darkness
threshold, which breaks the moment scan exposure changes.

### `tag.py` — difficulty is corpus-relative on purpose

Absolute thresholds produced **zero** `hard` questions on Std-1 content (the
numbers are too small), which silently made every difficulty-mixed blueprint
unsatisfiable. Now labelled by tertile. It's still a placeholder — `difficulty`
is meant to be overwritten by empirical failure rates once the solve UI exists.
`difficulty_source` records which you're looking at.

### `generate.py` — `Unclassified` is not a topic

Counting it against `max_per_topic` starved whole subjects out of generated
papers (Science dropped to 3 of a requested 7). It's excluded from the cap.

---

## The rule that must not be weakened

A question reaches a generated paper only if **all** of:

- it parsed cleanly (4 non-empty options, sane numbering, plausible stem),
- it has an answer from the book's own OMR answer sheet,
- that bubble was unambiguous (fill margin ≥ 0.25).

Enforced in SQL in `generate.py:ELIGIBLE`. On the measured sample this held back
both questions whose answer would have been wrong. **A generated paper with a
wrong answer key is worse than no paper** — this gate is the product.

---

## Priorities for the next session

1. **Inline figure recall — 50%, the real open problem.** Negative-space
   heuristic finds 3 of 6. Threshold tuning is exhausted; this needs ~50 pages
   annotated in Label Studio and a DocLayout-YOLO fine-tune. Alternative: scope
   figure questions out of v1. Decide before building more on top.
2. **Two-row option layouts.** Q2 of the sample lays options out 2×2 instead of
   1×4; the column detector models only the 4-across case and merges them.
3. **Confirm `--engine paddle` on the 3050 Ti.** All current numbers come from
   RapidOCR (same PP-OCR family, ONNX, bundled weights) because the dev sandbox
   couldn't reach Paddle's model hosts. Re-run `verify/score.py` with Paddle
   before trusting these numbers at scale.
4. **Review UI** (design doc §4.5) — page image left, editable fields right,
   `Approve / Fix / Reject`. ~20 flagged questions per paper need it, and every
   correction becomes training data for step 6.
5. **Embeddings + dedup** (`bge-small-en-v1.5`, `sqlite-vec`). Practice books
   recycle questions relentlessly; dedup at ingest, not at generation.
6. **Trained classifier** replacing heuristic tags once ~200 labelled per class.
7. **Curriculum tree + syllabus mapping** — tables already exist in `db.py`,
   unfilled. Retrieval first (embed → top-5 candidates), LLM second, with an
   explicit `NONE` escape. Never ask the model to pick from the full curriculum.
8. **Solve webapp** (FastAPI + Jinja2 + HTMX), then analytics.

Ship the PDF generator before the classifier. A working generator with mediocre
tagging beats a perfect classifier with no output.

## What the LLM is and isn't for

**Is:** repairing OCR noise into clean text; splitting flagged blocks into strict
JSON; first-pass topic classification before labelled data exists; extracting
parameterized templates for variant generation.

**Is not:** writing new questions from scratch. For Std-1 maths a 4B model
produces wrong answers, ambiguous phrasing, and four options where two are
correct. Generation must **assemble from the verified bank**. Invention is the
feature that quietly destroys trust in this product.

## Copyright note

The source is a commercial publication. Personal or single-classroom use is one
thing; distributing generated papers derived from it is another. Worth settling
before this grows. Not legal advice.