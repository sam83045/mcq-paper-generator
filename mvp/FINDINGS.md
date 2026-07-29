# MVP findings — what running it on your real book actually showed

Everything below is measured output from `qbank/` against
`1std_practice_paper_2_1.pdf` (8 pages, scanned, no text layer).
Ground truth for pages 1–2 was hand-transcribed by reading the scan.

---

## Headline numbers

| Metric | Result |
|---|---|
| Questions in the paper | 100 |
| Questions found | 98 (**98%**) |
| Parsed cleanly (no flags) | 78 / 98 (**80%**) |
| Approved for generation | 69 |
| **Answer key correct, approved subset** | **16 / 16 (100%)** |
| All-4-options exact, approved subset | 15 / 16 (94%) |
| Inline figures detected | 3 / 6 (**50%** — the weak spot) |
| Full ingest, 8 pages, CPU | **49 s** |

Measured on the 26-question ground-truth window; corpus-wide figures are the
pipeline's own counts.

**The gate works.** Both questions whose answer would have been wrong (Q17, Q22)
were flagged and held out of the approved pool. Nothing with a bad answer key
reached the generated paper.

---

## Five things the MVP settled that the design doc could only guess at

### 1. The circled digits are worse than expected — and they don't matter

The design doc called `①②③④` the single most common OCR failure point. Confirmed,
and then some. Tesseract renders `②` as `@)` and `③` as `GB)`; even RapidOCR/PP-OCR
silently drops markers on ~15% of option rows.

**But the fix isn't better OCR — it's ignoring the glyphs.** The four options sit
in rigidly consistent columns (x ≈ 310 / 760 / 1230 / 1700 at 300 DPI) down every
page. Detecting those columns from the markers that *did* survive, then assigning
every text box to a column, recovers the options whose markers were lost entirely.

Clean-parse rate, same pages, same OCR: **7% → 60% → 80%** as this went from
marker-splitting, to column-splitting, to column-splitting plus cleanup.

> Recommendation: keep the normalization map from the design doc, but treat
> geometry as the primary signal and the marker glyph as a hint.

### 2. Your book ships its own answer key, and it's machine-readable

Page 8 is an OMR sheet — two filled-bubble grids, one per practice paper.
Reading it gives **98/100 answers for Paper 2, verified exact on all 16 rows I
checked by eye**.

This is a much bigger deal than it sounds. §4.4 of the design doc ranked answer
sources: key page > handwritten ticks > manual entry. You have the best one, in a
format that's pure geometry. **Tick-mark detection can be dropped entirely** — it
was the sketchiest part of the plan and you don't need it.

Two implementation notes worth keeping:
- Chained clustering of the bubbles *fails* — a fraction of a degree of scan skew
  smeared all four of block 1's columns into a single 205-bubble blob. Fitting a
  lattice by population-filtered peak detection is immune.
- Decide "filled" by comparing the four bubbles in a group, never by an absolute
  darkness threshold. The margin between darkest and runner-up doubles as a
  confidence score, and it's what lets the pipeline say "I don't know" on 2 rows
  instead of guessing.

### 3. Absolute difficulty thresholds produce zero `hard` questions

The heuristic from the design doc (digit magnitude + figure + stem length +
position) never crossed the `hard` bar on Std-1 content — the numbers are simply
too small. Every difficulty-mixed blueprint then became unsatisfiable, silently
returning a 16-question paper when 20 were requested.

Switched to **corpus-relative tertiles**: "the hardest third of what we have".
Still a placeholder, still labelled `difficulty_source`, still meant to be
overwritten by real attempt data — but it's a defensible statement and it makes
blueprints solvable. Blueprint went from unsatisfiable to satisfied on attempt 1.

### 4. A missed question is more dangerous than a mangled one

Q4 was never detected. Its text didn't vanish — it was absorbed into Q3, which
then passed *every* structural check (four options, sane numbering, plausible
stem) while carrying someone else's answers. It was approved.

The fix is cheap: when a numbering gap is found, flag the question *before* the
gap too. Worth carrying into the full build, because this failure is invisible if
you only inspect the questions you did extract.

Same class of bug: `"how much?"` survived as a complete question after its
arithmetic was lost. Now flagged as too short to be a question.

### 5. Inline figure detection is the real unfinished problem — 50%

The negative-space heuristic works but under-fires: 3 of 6 figures on the
ground-truth pages, 5 across the whole document where there should be ~15–20.

The tension is real: the detector's biggest false positive is *the circled option
markers themselves* — when OCR drops a marker, the glyph survives into the
residual ink and looks exactly like a small figure. The first run produced **232
"figures"** on 8 pages, mostly dropped markers. Tightening the size filter
relative to text height killed the false positives and took the true positives
with them.

This confirms the design doc's §10.1 call: it's the hardest problem in your
corpus and it's the one thing that will need annotation + a fine-tune rather than
cleverness. Budget for it or decide figures are out of scope for v1.

---

## What's in the generated paper

`out/paper.pdf` — 20 questions, blueprint-satisfied on the first attempt
(Maths 13 / Science 7, easy 8 / medium 8 / hard 4), rendered to look like the
source book: circled markers, four-column options, section dividers, running
footer, `break-inside: avoid` so no question splits across pages.

`out/answer_key.pdf` — every answer read from the book's own OMR sheet and past
the verification gate.

---

## Known defects, honestly

| Defect | Where | Severity |
|---|---|---|
| Inline figures 50% recall | `figures.py` | **High** — the open problem |
| Two-row option layouts merge into one option (Q2) | `segment.py` | Medium — a second layout the column detector doesn't model |
| Figure-bearing questions shift the option columns (Q5, Q26) | `segment.py` | Medium — correctly *flagged*, not silently wrong |
| One question in 50 missed entirely (Q4, Q55) | `segment.py` | Medium — now flags its neighbour |
| Occasional trailing digit in an option | `segment.py` | Low — cosmetic |
| `Intelligence` section never detected | `segment.py` | Low — this paper only prints `... Maths ...` and `... Science ...` dividers, though the answer sheet implies Q51–75 are Intelligence. Worth cross-checking against the sheet's own column headers. |

## What is *not* built

Deliberately out of scope for a decision-making MVP: review UI, embeddings and
dedup, curriculum tree and syllabus mapping, the trained classifier, the solve
webapp, variant generation. The schema in `db.py` already has tables for the
curriculum tree and tags so they can be filled without a migration.

---

## The decision this was built to inform

The approach holds up. The pipeline shape from the design doc — rules first,
validation gates, models only where rules fail — survived contact with your
actual scans, and the answer-key gate is doing exactly the job it was supposed
to do.

Two things would change in the full build:

1. **Geometry before glyphs.** Column detection should be the primary option
   splitter, not a fallback. This was the single biggest accuracy win.
2. **Figures need annotation, not tuning.** ~50 pages in Label Studio and a
   DocLayout-YOLO fine-tune, or drop figure questions from v1. No amount of
   threshold-fiddling gets past ~50% here — I tried.

Everything else — Qwen3 for repairing flagged blocks, embeddings for dedup,
the curriculum tree, the review UI — is still worth building, and none of it is
blocked by what this MVP found.
