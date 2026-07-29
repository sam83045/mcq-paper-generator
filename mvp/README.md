# Question Bank MVP — end-to-end thin slice

Scanned practice paper → OCR → structured questions → SQLite → a **new** generated
paper as PDF, with a verified answer key.

Built and measured against your real 8-page `1std_practice_paper_2_1.pdf`.
Nothing here is mocked: every number in `FINDINGS.md` came from running this code
on that file.

**This directory is now a frozen historical record, not the active codebase.**
`qbank/` (the OCR/segment/generate pipeline) was promoted to the repo root
once the production platform (`app/`) started reusing it — see
`docs/architecture.md`. The commands below still reproduce the exact
measured MVP run; they're just written to run from the **repo root** now,
not from inside `mvp/`.

```
sample.pdf ──► [ingest] ──► questions.db ──► [generate] ──► paper.pdf
                 │            + assets/                     answer_key.pdf
                 └─ OCR, segmentation, figure crops,
                    OMR answer-key reading, heuristic tagging
```

## Run it

All commands below run from the **repo root** (one level up from this file):

```bash
pip install -r requirements.txt

# 1. ingest the scanned book
python -m qbank.ingest mvp/sample.pdf --db mvp/questions.db --work mvp/work --engine rapidocr

# 2. generate a new paper from the bank
python -m qbank.generate mvp/blueprints/std1_mixed_20.yaml \
       --db mvp/questions.db --out mvp/out/paper.pdf --key mvp/out/answer_key.pdf

# 3. score the pipeline against hand-transcribed ground truth
python mvp/verify/score.py mvp/questions.db mvp/verify/ground_truth.json
```

Or just run `mvp/run_all.sh` from the repo root, which chains all three.

On your laptop, swap the OCR engine for the GPU one from the design doc:

```bash
python -m qbank.ingest mvp/sample.pdf --db mvp/questions.db --engine paddle   # PaddleOCR
```

## OCR engines

`qbank/ocr.py` puts the engine behind an interface so this stays a decision you
can revisit, not something welded into the pipeline.

| Engine | Flag | Notes |
|---|---|---|
| RapidOCR | `--engine rapidocr` | **Default here.** PP-OCR weights shipped as ONNX *inside the wheel* — no model download, no paddle runtime, CPU-only. ~6 s/page. |
| PaddleOCR | `--engine paddle` | PP-OCRv5, the design doc's choice. Needs to download weights on first run; use this on your 3050 Ti. |
| Tesseract | `--engine tesseract` | Kept only as a baseline. It mangles the circled digits — see FINDINGS. |

RapidOCR was chosen for this MVP because the sandbox had no access to Paddle's
model hosts. It is the same PP-OCR model family, so the accuracy numbers should
transfer closely to `--engine paddle` on your machine.

## Layout

`qbank/` (the pipeline itself) now lives at the **repo root**, not in this
directory - see the note at the top of this file. What's left here:

```
mvp/
  blueprints/      YAML paper specs
  verify/          ground truth + scoring harness
  sample.pdf       the original scanned book (gitignored - copyrighted)
  run_all.sh       reproduces the exact measured MVP run
```

`qbank/` itself, for reference:

```
qbank/
  normalize.py   character normalization; protects ①②③④ from NFKC
  ocr.py         engine interface + 3 backends
  segment.py     lines → question blocks → stem/options, with validation
  figures.py     negative-space inline figure detection and cropping
  answerkey.py   OMR bubble reader for the book's own answer sheet
  tag.py         heuristic topic / qtype / difficulty rules
  db.py          SQLite schema (same shape as the full design)
  jobs.py        job queue table, shared with app/ (added for the platform)
  ingest.py      the ingest CLI
  generate.py    blueprint sampling + WeasyPrint rendering
```

## The one rule that matters

A question reaches a generated paper only if **all** of:

- it parsed cleanly (four non-empty options, sane numbering, plausible stem),
- it has an answer from the book's own answer sheet,
- that bubble was unambiguous (fill margin ≥ 0.25).

Enforced in SQL in `generate.py`, not in a comment. Everything else stays in the
review queue. On the measured sample this gate produced **100% correct answer
keys** on the approved subset while holding back both questions whose answers
would have been wrong.
