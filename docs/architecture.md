# Architecture — question bank platform (post-MVP)

Status: **all open questions resolved as of 2026-07-29 — pending final
sign-off before implementation starts.** Every decision point raised during
drafting (infra, tenancy, roles, judge/HITL flow, upload batching, queue
scoping) has an answer, marked RESOLVED with a date inline. Nothing has been
implemented yet.

The MVP (`mvp/`, see `mvp/FINDINGS.md`) answered the question "does rules-first
OCR + a verified-answer gate actually work on this book?" Yes, measurably. It
is not the platform. This doc is the platform.

---

## 1. What changes from the MVP

The MVP hardcodes almost everything a real product can't:

| MVP (fine for a decision-making slice) | Platform requirement |
|---|---|
| One book, one run, CLI only | Many uploads, many users, ongoing |
| No review step — flags exist, nobody looks at them | HITL review is the product |
| No accounts, no roles | Google-authenticated accounts, Super Admin / Teacher roles |
| Engine choice is a CLI flag | Config, per deployment or per tenant |
| `assets/` copied by hand between stages | Real storage, addressed by ID |

None of the MVP's *pipeline logic* is wrong — segment.py's column-geometry
approach, the answer-key verification gate, the tagging heuristics are all
measured and documented in `CLAUDE.md`. The platform reuses that logic behind
a service boundary; it does not re-derive it.

**RESOLVED 2026-07-29 — repo layout: `qbank/` promoted to the repo root,
`mvp/` frozen.** Phase 1 was initially built inside `mvp/webapp/` as a
low-stakes default; once it actually shipped, that placement stopped making
sense — this doc's own opening line says `mvp/` "is not the platform."
Executed: `qbank/` moved from `mvp/qbank/` to the repo root as the single
shared package; the platform moved to a new top-level `app/` (containing
`app/webapp/`); `requirements.txt`, `Dockerfile`, `Dockerfile.gpu` moved to
the repo root; a new `data/` directory (gitignored) holds the platform's
live database and working files, kept separate from `mvp/`'s frozen demo
artifacts (`sample.pdf`, `questions.db`, `work/`) used to reproduce
`FINDINGS.md`. `mvp/` no longer grows — it stays runnable (via updated
paths in `mvp/README.md` / `mvp/run_all.sh`) purely to reproduce the
originally measured numbers. Verified by re-running phase 1's job-queue
demo from the new location: byte-identical results to the pre-move run.

---

## 2. End-to-end flow

```
                    ┌─────────────────────────────────────────┐
                    │  1. Upload (PDF / PNG / JPG)             │
                    │     — user picks class/subject context   │
                    └───────────────────┬───────────────────────┘
                                        ▼
                    ┌─────────────────────────────────────────┐
                    │  2. Digitize (ingest pipeline, async)     │
                    │     OCR → segment → figures → answer key  │
                    │     — same qbank/ logic as the MVP        │
                    └───────────────────┬───────────────────────┘
                                        ▼
                    ┌─────────────────────────────────────────┐
                    │  3. LLM-as-judge pass                     │
                    │     scores each digitized question for    │
                    │     structural/content errors BEFORE it   │
                    │     reaches a human                        │
                    └───────────────────┬───────────────────────┘
                              ┌─────────┴─────────┐
                              ▼                   ▼
                       judge: looks clean     judge: flagged
                              │                   │
                              ▼                   ▼
                    ┌─────────────────────────────────────────┐
                    │  4. HITL review queue                     │
                    │     page image left, editable fields      │
                    │     right, Approve / Fix / Reject          │
                    │     (design doc §4.5 in CLAUDE.md's        │
                    │     original roadmap — same UI, now built) │
                    └───────────────────┬───────────────────────┘
                                        ▼
                    ┌─────────────────────────────────────────┐
                    │  5. Approved question bank                │
                    │     (same eligibility gate as MVP:         │
                    │     4 clean options + verified answer)     │
                    └───────────────────┬───────────────────────┘
                                        ▼
                    ┌─────────────────────────────────────────┐
                    │  6. Paper generation (existing generate.py)│
                    └─────────────────────────────────────────┘
```

Two things worth calling out because they're easy to get backwards:

- **The judge pass triages, it does not replace HITL.** **RESOLVED
  2026-07-29:** a judge-clean question still requires a human click before
  it's "approved" — it never fully skips a person. What the judge changes is
  *queue ordering and cost*, not whether a human is in the loop: clean-looking
  questions get a fast-path (one-click approve on the judge's "looks clean"
  verdict) while flagged ones get full manual review. This keeps the same
  spirit as the MVP's answer-key gate — nothing reaches the bank on a model's
  say-so alone.
- **The judge needs the same non-invention discipline as ingest's LLM use.**
  `CLAUDE.md`'s "What the LLM is and isn't for" section already draws this
  line for repair/classification. A judge model scores and explains; it does
  not rewrite the question to make it pass. If it edits, that edit is itself
  a suggested fix a human approves — same as any other "Fix" action.

---

## 3. Roles & multi-tenancy

Minimum shape, informed by "different classes, different admin roles, few
more configurations":

| Role | Scope | Can do |
|---|---|---|
| **Super admin** | Org-wide | Manage classes, manage teachers, global config (which OCR engine, which judge model, retention policy) |
| **Teacher** | **All classes — not scoped** (see below) | Upload source material, run/monitor digitization, HITL review (Approve/Fix/Reject), generate papers — for any class, not just ones they're specifically assigned to |
| *(maybe)* **Viewer** | Read-only | Browse the approved bank, generate papers, no review access |

**RESOLVED 2026-07-29 — teacher scope: unrestricted across all classes**,
for every action (upload, review, generate) — not just uploading. `class_id`
stops being an access boundary for the Teacher role; it's an organizing tag
on the data (which blueprint, which subject config applies), not a
permission check. Only Super Admin is functionally distinct (org
management, global config). This simplifies §5's data model: no
`user_class_role` join table needed, just `user.role` (`super_admin` |
`teacher`).

**RESOLVED 2026-07-29 — tenancy model:** on-premise, single organization,
local users only (§4). "Class" is a **soft scoping field** (`class_id` on a
shared DB), not hard tenant isolation — there's no cross-org boundary to
enforce, since there's only one org. Roles/scoping below exist for
convenience and mis-click protection within that one deployment, not to wall
off mutually-untrusted tenants.

**RESOLVED 2026-07-29 — role granularity:** class-admin and reviewer collapse
into a single **Teacher** role for now — the same person typically does both
for their own class. Split them into separate roles later only if a real
separation-of-duties need shows up; don't build it speculatively.

**RESOLVED 2026-07-29 — queue scoping** (superseded/broadened by the
unrestricted-teacher-scope decision above, recorded here for history): no
per-subject or per-class assignment mechanism — first-come-first-served
across the *entire* review queue, since any teacher can review any class's
questions. Revisit only if this becomes a real coordination problem in
practice (teachers stepping on each other, no visibility into who's working
what), not speculatively.

**RESOLVED 2026-07-29 — authentication: Sign in with a regular Google
account (OAuth2/OIDC).** No self-hosted identity provider (no Keycloak),
consistent with keeping infrastructure minimal (§4a made the same call on
Celery/Redis). Two things this implies that aren't optional, because Google
accounts are public/free and this is a private on-prem tool:

- Google only *authenticates* ("this person controls this email address").
  **Authorization stays local** — the `user` table (§5) still holds the
  email → role → class mapping, populated by a Super Admin. There is no
  self-service signup: a Google login that isn't already on the allowlist is
  rejected, not auto-provisioned.
- This is the one piece of the system that makes an outbound call off the
  local box (to Google's OAuth endpoint) during login. Everything else —
  data, ingest, judge, generation — stays on-premise as decided in §4;
  identity verification is the sole exception, and only at login time.

---

## 4a. Job queue & progress tracking — RESOLVED 2026-07-29

**SQLite job table, no new infrastructure.** A `job` table (status:
queued/running/done/failed, progress, error message) lives in the same
SQLite DB as everything else. A single background worker process pulls jobs
off it one at a time — this single-worker constraint is *what makes it a GPU
queue* (§4's serialization requirement falls out for free, no separate broker
needed). A dashboard page in the webapp (FastAPI + Jinja2 + HTMX, per
`CLAUDE.md` roadmap item 8) queries that same table and live-updates via
HTMX polling.

Rejected: Celery + Redis + Flower — more powerful and battle-tested, but adds
two infrastructure dependencies (a Redis broker, separate worker processes)
for a deployment that has exactly one GPU and doesn't need horizontal
scaling or multi-machine distribution. Revisit only if this ever needs to
span more than one box.

---

## 4. Infrastructure — RESOLVED 2026-07-29

**On-premise only.** Single box — likely the same TUF F15 / RTX 3050 Ti (4GB
VRAM) the MVP was measured on — serving local users only (LAN, not public
internet). No cloud APIs, no hosted GPU, no multi-org SaaS. This confirms the
MVP's original "100% local" premise carries forward unchanged rather than
forking.

Concrete implications of that choice:

- **The judge model is a local model via Ollama** (e.g. Qwen3:4b, already
  referenced in `CLAUDE.md`'s VRAM-unload example), not a cloud API. Same 4GB
  ceiling, same "batch size 1, pipeline don't parallelize" rule the ingest
  stage already lives by.
- **One GPU, many potential concurrent users — this is a new constraint the
  MVP never had.** The MVP was single-user, single-run, one thing on the GPU
  at a time by construction (a CLI invocation). A web UI with multiple local
  users means someone could trigger an ingest job while someone else's HITL
  review triggers a judge-model call — both want the same 4GB card at once.
  **This needs a serialized GPU job queue**: ingest (OCR), judge scoring, and
  any future embedding calls (roadmap item 5) all queue for the same
  single-worker GPU lane, regardless of how many users are looking at the
  review UI concurrently. The UI itself (browsing, HITL approve/fix/reject
  clicks, paper generation) is CPU-only and can serve multiple users
  concurrently without contention — only GPU-bound work needs the queue.
- **No public-internet security posture needed** (no auth-at-scale, no rate
  limiting against abuse, no multi-tenant data isolation between untrusted
  orgs) — this is a private LAN tool. Role-based access within one
  organization is still worth having (§3), but it's protecting against
  mis-clicks and scoping convenience, not a hostile public actor.
- **Deployment is "run this on one machine," not "provision infrastructure."**
  Docker Compose (or similar) bundling the CPU web/API image + the GPU
  ingest/judge image, both already built for the MVP, is probably sufficient
  — no k8s, no autoscaling, no separate environments per tenant.

---

## 4b. Application architecture — RESOLVED 2026-07-29

**Modular monolith, split only by CPU/GPU** — not a full microservices
architecture. One shared codebase (`qbank/` core logic reused as-is per §1),
one SQLite database, but exactly **two runtime processes**, matching the two
Docker images already decided in §4:

- **CPU process**: web UI, API, `generate.py`, the dashboard.
- **GPU process**: ingest, judge — pulls jobs off the shared `job` table
  (§4a) one at a time.

There is no network API between the two, no service discovery, no
independent scaling knob — **the job table *is* the coordination mechanism**
between them, not a message broker or REST calls. This was the lower-cost
option given everything already resolved: single box (§4), no k8s, no
Celery/Redis (§4a), single org (§3). A full microservices split (separate
auth/ingest/review/generation services, each independently deployable, each
maybe with its own datastore) buys independent scaling this deployment has
no use for, and would directly reopen decisions already made against it.

**RESOLVED 2026-07-29 — frontend: server-rendered HTML + HTMX, not React.**
Confirmed after phase 1 shipped using exactly this (`webapp/main.py` +
Jinja2 templates + a locally-vendored `htmx.min.js`, no CDN dependency).
FastAPI renders HTML directly; no separate JSON API layer, no npm/build
step, no split frontend codebase. This includes the upcoming HITL review
screen (page image left, editable fields right, Approve/Fix/Reject) — HTMX
handles inline edit and partial-page swaps without needing full client-side
state management. Same reasoning as every other infra-minimizing call in
this doc: React would add a real second codebase (its own build tooling,
`package.json`, `node_modules`) for a small on-premise tool, which cuts
against both "minimal infrastructure" and "easily readable code."

---

## 5. Data model — what's new vs. `mvp/qbank/db.py`

The MVP schema already has tables that exist unfilled for exactly this
reason (`curriculum_node`, `question_curriculum`, `tag`/`question_tag`,
`paper`/`paper_question`). What's genuinely new:

- **Tenancy**: `class` (or `org`) table; `class_id` foreign key on
  `source_document`, `question`, `paper` — assuming the soft-scoping answer
  from §3.
- **Users & roles**: `user` (keyed by Google account email, per §3's
  auth decision — no local password ever stored) with a flat `role` column
  (`super_admin` | `teacher`) — no `user_class_role` join table needed, since
  teacher access is unrestricted across classes (§3). `user` rows are
  Super-Admin-created (the allowlist), not self-service — a Google login for
  an email with no `user` row is rejected, not auto-provisioned.
- **Upload provenance**: MVP's `source_document` assumes one clean scanned
  PDF. Per §6's resolution, an upload is a **batch of one or more files**
  (PDF and/or individual PNG/JPG pages) treated as one logical document — the
  schema needs an `upload_batch` (or similar) that owns 1..N `source_file`
  rows, each contributing one or more ordered pages to the same page
  sequence `ingest.py` already loops over. Track per batch: uploader,
  timestamp, class_id; per file: original filename, file type, page order
  within the batch.
- **Audit trail — RESOLVED 2026-07-29, scope confirmed: covers upload
  *and* review, not just review.** Every question tracks who uploaded it and
  when, and every subsequent edit (judge repair, teacher fix, re-verification)
  records who changed what and when — an append-only log, not a
  mutation-in-place. `question.flags` (JSON array) exists in the MVP but is a
  snapshot, not a history; this needs its own `question_event` (or similar)
  table from day one. This is also the training-data source `CLAUDE.md`'s
  roadmap item 6 depends on ("every correction becomes training data") — an
  append-only log is what makes that roadmap item implementable at all.
- **Duplicate detection at upload — RESOLVED 2026-07-29.** When a question
  is uploaded, check it against the existing bank; on an exact match, show
  the uploader "100% match with existing" rather than silently creating a
  duplicate row. Start simple — normalize stem+options (reusing
  `normalize.py`'s existing cleanup) and hash/compare for an *exact* match —
  as a fast check at upload/ingest time. This is deliberately narrower than
  `CLAUDE.md` roadmap item 5's embeddings-based **near**-duplicate detection
  (`bge-small-en-v1.5` + `sqlite-vec`, catching reworded-but-same questions);
  that stays a separate, later capability. Exact-match dedup is cheap enough
  to build into phase 2 (upload + digitize) rather than waiting for phase 6.
- **Judge output**: a place to store the judge's verdict + explanation per
  question, separate from human review state, so "why did the judge flag
  this" is inspectable independent of what the reviewer decided.

---

## 6. Digitization approach — carried forward, not re-litigated

`CLAUDE.md`'s "What the LLM is and isn't for" section already settled this
for ingest, and it applies unchanged to the judge:

> **Is:** repairing OCR noise into clean text; splitting flagged blocks into
> strict JSON; first-pass topic classification; extracting parameterized
> templates.
> **Is not:** writing new questions from scratch.

Concretely: the rules-first pipeline (`segment.py`'s column-geometry
approach, `answerkey.py`'s lattice-fit OMR reader) stays the primary
extraction path — it's cheap, deterministic, and already measured at 80%
clean-parse. LLM involvement is repair-on-flagged-blocks and judge-scoring,
not primary extraction. Do not replace the column detector with "just ask a
vision model to read the page" — that was never what made this pipeline
work, and CLAUDE.md's segment.py notes explain exactly why geometry beats
glyph-reading on this material.

One new wrinkle the MVP never had to handle: **raw image uploads (PNG/JPG),
not just multi-page PDFs.** **RESOLVED 2026-07-29:** the answer key is not
optional — it always gets uploaded alongside the questions, same as the
book's own OMR sheet in the MVP. What's new is the *packaging*: a user can
upload **multiple files in one batch** (e.g. several photographed pages as
separate PNG/JPG files, not one continuous PDF), and the OMR/answer-sheet
page may be one of those separate files rather than the last page of a
single PDF.

Concretely, this means an "upload" is a **batch of one or more files**
treated as one logical document, not necessarily one PDF. `ingest.py`'s
existing per-page loop (`read_answer_sheet` probing each page for a full
100-row resolved bubble grid, `rasterize` turning PDF pages into per-page
images) already treats a document as an ordered sequence of page images —
the platform version needs to build that same ordered page sequence from
either PDF pages **or** a set of separately-uploaded image files, then run
the unchanged per-page loop over it. The eligibility gate itself
(`generate.py:ELIGIBLE` — clean parse + verified answer + unambiguous fill)
does not change at all; only how the input batch gets turned into an ordered
page sequence changes.

**RESOLVED 2026-07-29 — figure-based answer-key discrepancies go to HITL,
not the automated gate.** While fixing a PaddleOCR-specific `segment.py`
regression, found that questions requiring visual interpretation to answer
(a shaded-grid figure, a clock face) are exactly where a book's own printed
answer key and a hand-transcribed verification fixture are most likely to
disagree — a human transcriber can mis-solve a figure the same way an OCR
pipeline can mis-read text. Confirmed by direct inspection (cropping the
actual OMR bubble and the actual question figure) that the pipeline was
reading both correctly in the one case that came up; the disagreement was
between the book's key and the test fixture, not a parsing bug. No gate or
threshold change: this is precisely what HITL review exists for. **Don't
try to make the automated `margin ≥ 0.25` gate smarter about figure
questions specifically** — it was never meant to validate answer
*correctness* against external truth, only bubble-fill *confidence*.

**OPEN — figures in the OPTIONS, not just the stem.** Everything above (and
`figures.py`) assumes a figure belongs to the question *stem* — it gets
anchored into `q.stem` as a `[[FIG:id]]` token, lead or trail. There's no
handling anywhere in the pipeline for a question where the **options
themselves are images** (e.g. "which shape comes next" with four small
diagrams instead of four text strings) — `option.text` is `NOT NULL` text
only; there's no per-option asset reference in the schema, and
`figures.py`'s `attach_to_questions` has no concept of "this blob belongs to
option 3," only "this blob belongs to question N." A question with
image-based options would currently either get its figure mis-anchored into
the stem, or silently produce blank/garbage option text. Given `CLAUDE.md`
already calls inline figure recall "the real open problem" at 50% for the
*simpler* stem-only case, figure-based options are a harder version of the
same unsolved problem, not a new one. Recommend: **for v1, if any option
looks like it isn't clean OCR-able text (an image blob overlapping an
option's column), flag the whole question for HITL rather than attempting
per-option figure extraction** — consistent with "a wrong/missing answer
gets flagged, never guessed." Building real per-option figure extraction is
a `CLAUDE.md` roadmap-item-1-sized effort (annotation + fine-tune), not
something to bolt on incidentally here.

---

## 7. Phased / agile roadmap

Ordered so each phase is independently demoable and evaluable before the
next starts — matches "iterative, evaluate in between."

1. ~~Build the job table + single worker + dashboard skeleton~~ **DONE
   2026-07-29** (§4a). `qbank/jobs.py` + `webapp/worker.py` + `webapp/main.py`.
   Tested end to end: queued a real ingest job through the dashboard, watched
   it go queued → running → done, result matched the measured baseline
   exactly. Ingest, judge scoring, and future embeddings all serialize
   through this same mechanism.
2. ~~Upload + digitize, no UI polish~~ **DONE 2026-07-29.**
   `qbank/ingest.py` gained `build_page_sequence()` + `run_batch()`
   (multi-file batches, PDFs and/or images, alongside the untouched
   single-PDF `run()` mvp/ still uses) and `qbank/dedup.py` (exact-match
   duplicate detection via a content hash, `duplicate_of_id` on `question`).
   `app/webapp/main.py` gained a real multi-file upload form
   (`POST /upload`); `worker.py` calls `run_batch()`. Tested end to end:
   uploaded `sample.pdf` (98 found, 0 duplicates, matches the known
   baseline exactly), then uploaded it again (`duplicates_found: 98` — every
   question correctly matched). Re-verified the frozen `mvp/` baseline is
   still byte-identical after these changes (96.2% recall, 16/16 correct).
3. **HITL review queue.** The design already exists conceptually
   (`CLAUDE.md` roadmap item 4: page image left, editable fields right,
   Approve/Fix/Reject). Build this against the *existing* MVP-flagged
   questions first — it doesn't need the judge to be useful.
4. **LLM-as-judge triage.** Insert the judge stage between digitize and
   review. Evaluate: does it actually reduce reviewer time, or just add a
   step? Measure before assuming yes.
5. **Roles & auth.** Once the single-user flow works end to end, layer in
   Google sign-in and the Super Admin / Teacher role table (simpler than
   originally sketched — no per-class permission scoping to build, since
   teacher access is unrestricted). Retrofitting auth onto a working
   single-user flow is cheaper than building it speculatively first. `class`
   itself (as a data tag on questions/blueprints) can exist from phase 2 —
   it's only the *permission* layer that waits for phase 5.
6. **Everything already on `CLAUDE.md`'s roadmap that multi-tenancy doesn't
   block:** embeddings + dedup (item 5), curriculum mapping (item 7), the
   solve webapp (item 8). Re-sequence these relative to 1-5 as priorities
   shift — they're independent of the HITL/RBAC work.

---

## 8. Open questions — index

Collected from above, so this doc is scannable for what still needs a
decision:

1. ~~Does a judge-clean question ever skip human review entirely, or always
   get at least a fast-path approval?~~ **RESOLVED 2026-07-29: always at
   least a fast-path human click** — never fully skips a person. (§2)
2. ~~Hard tenancy isolation vs. soft `class_id` scoping?~~ **RESOLVED
   2026-07-29: soft scoping** — single on-prem org, no cross-tenant
   isolation needed. (§3)
3. ~~What's the actual role list — is class-admin/reviewer ever one
   person?~~ **RESOLVED 2026-07-29: yes, collapsed into one "Teacher" role —
   further refined same day to be unrestricted across all classes, not
   scoped to one.** (§3)
4. ~~Local-first vs. cloud-hosted, especially for the judge model.~~
   **RESOLVED 2026-07-29: local-first, on-premise only**, same box as the
   MVP. New follow-on from this: the GPU job queue design (ingest + judge +
   future embeddings all serialize on one 4GB card) needs to be designed
   before phase 4 (judge) or phase 6 (embeddings) starts. (§4)
5. ~~Answer source for OMR-less uploads (single images, no answer-key
   page).~~ **RESOLVED 2026-07-29: the answer sheet is always uploaded
   alongside the questions** (possibly as a separate file in a multi-file
   batch) — same OMR-based answer source as the MVP, just a more flexible
   input packaging. (§6)
6. ~~Job queue implementation + progress UI?~~ **RESOLVED 2026-07-29:
   SQLite job table + single worker + HTMX dashboard**, no Celery/Redis.
   (§4a)
7. ~~Authentication / SSO?~~ **RESOLVED 2026-07-29: Sign in with a regular
   Google account (OAuth2/OIDC), no self-hosted IdP.** Authorization
   (email → role) stays local via an admin-managed allowlist — Google only
   proves identity, not access. (§3)
8. ~~Does upload/edit metadata (who, when) get tracked?~~ **RESOLVED
   2026-07-29: yes, append-only — covers uploads and every edit, not just
   review actions.** (§5)
9. ~~What happens if the same paper is uploaded twice?~~ **RESOLVED
   2026-07-29: exact-match check at upload time, flagged to the uploader as
   "100% match" — separate from and earlier than the embeddings-based
   near-duplicate detection already on the roadmap.** (§5)
10. ~~Monolith vs. microservices?~~ **RESOLVED 2026-07-29: modular monolith,
    split only by CPU/GPU (two processes, one codebase, one DB), coordinated
    via the job table — no full microservices split.** (§4b)
11. ~~React or server-rendered HTML?~~ **RESOLVED 2026-07-29: server-rendered
    HTML + HTMX, confirmed after phase 1 shipped with it** — no React, no
    separate frontend build/codebase, including for the upcoming HITL review
    screen. (§4b)
12. ~~Should the platform keep growing inside mvp/?~~ **RESOLVED 2026-07-29:
    no — `qbank/` promoted to the repo root, platform moved to a new `app/`,
    `mvp/` frozen as a historical record.** (§1)
13. ~~Should the eligibility gate be hardened against figure-based
    answer-key discrepancies (book vs. hand-transcribed ground truth)?~~
    **RESOLVED 2026-07-29: no — HITL review is the right place for this,
    not the automated gate.** (§6)
14. **STILL OPEN — questions where the OPTIONS themselves are figures, not
    just the stem.** No handling anywhere in the pipeline or schema today.
    Recommended default: flag for HITL rather than attempt per-option
    figure extraction in v1. (§6)

    **Confirmed real, not hypothetical** — Q56 in the sample ("Which of the
    following figure is exactly similar to the given figure?", a spatial-
    reasoning item with 4 pattern-grid options) hits this exactly. Checked
    what the pipeline actually produced: options came back as `''`, `'☆'`,
    `'△ 2 O'`, `'文 △ 4 o'` — OCR noise from trying to read line-drawings as
    text. **The safety gate holds** (flagged `blank option`, stays `raw`,
    never reaches an approved paper) — but HITL review gets zero help on
    this question type: no figure crops for the options, just noise text
    next to the original scan. Implication for the review UI (roadmap phase
    3): for this question type, "editable fields right" needs an
    **attach-image-as-option-content** action, not just a text edit box —
    plain text editing has nothing useful to start from here.
