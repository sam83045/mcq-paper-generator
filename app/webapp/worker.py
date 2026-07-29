"""
The background worker.

This is the ONLY program allowed to touch the GPU/OCR pipeline. It runs as
its own separate process - start it from the repo root with
`python -m app.webapp.worker` - completely apart from the website (main.py).
All day long it does the same simple loop:

    1. Look in the job table for the oldest job still waiting ("queued").
    2. If there is one, mark it "running" and actually do the work.
    3. When it finishes, mark it "done" (with the results) or "failed"
       (with the error message).
    4. Go back to step 1.

Why a separate process instead of just doing the work inside the website?
Because ingest uses the GPU/CPU-heavy OCR engine, which can take a minute or
more per document. If the website did that directly, the page would hang
for that whole time for whoever clicked the button. This way the website
stays instantly responsive - it just writes a row and walks away - while
this worker grinds through the actual work in the background.

Only one copy of this worker should ever run at a time. That's what keeps
GPU jobs from overlapping and running out of the RTX 3050 Ti's 4GB of
video memory (see docs/architecture.md section 4).
"""
import sys
import time
import traceback

from qbank import db, jobs
from qbank.ingest import run_batch as run_ingest_batch

# Same data/ directory main.py uses - both processes must point at the same
# database file. See the comment in main.py for why this isn't just
# "questions.db" the way the old mvp/ CLI scripts had it.
DB_PATH = "data/questions.db"
WORK_DIR = "data/work"


def handle_ingest_job(con, job) -> dict:
    """Actually run the ingest pipeline for one "ingest" job.

    `job` is the row from the job table. Its payload tells us which file(s)
    to scan (an upload can be one or more files - see build_page_sequence()
    in qbank/ingest.py) and which OCR engine to use.
    """
    import json

    payload = json.loads(job["payload"] or "{}")
    file_paths = payload["file_paths"]
    engine = payload.get("engine", "rapidocr")
    uploaded_by = payload.get("uploaded_by") or "unknown"

    jobs.update_progress(con, job["id"], f"Scanning {len(file_paths)} file(s) with {engine}...")

    # Each job gets its own work subfolder (named after the job id) so two
    # uploads processed back-to-back never trip over each other's page
    # images - the worker only ever runs one job at a time, but old work
    # folders from earlier jobs should stay untouched for debugging.
    job_work_dir = f"{WORK_DIR}/job_{job['id']}"
    stats = run_ingest_batch(
        file_paths, db_path=DB_PATH, engine_name=engine, work=job_work_dir,
        source_label=f"upload by {uploaded_by}",
    )

    jobs.update_progress(con, job["id"], "Done.")
    return stats


# Every job_type we know how to run. Adding a new kind of background task
# later (e.g. "judge" for the LLM-judge pass) just means adding one more
# entry here.
JOB_HANDLERS = {
    "ingest": handle_ingest_job,
}


def run_one_job(con, job) -> None:
    """Run a single job from start to finish, updating its status as we go."""
    print(f"[worker] starting job {job['id']} ({job['job_type']})", file=sys.stderr)
    jobs.mark_running(con, job["id"])

    handler = JOB_HANDLERS.get(job["job_type"])
    if handler is None:
        jobs.mark_failed(con, job["id"], f"Unknown job type: {job['job_type']}")
        return

    try:
        result = handler(con, job)
        jobs.mark_done(con, job["id"], result)
        print(f"[worker] finished job {job['id']}", file=sys.stderr)
    except Exception:
        error_text = traceback.format_exc()
        jobs.mark_failed(con, job["id"], error_text)
        print(f"[worker] job {job['id']} FAILED:\n{error_text}", file=sys.stderr)


def main() -> None:
    con = db.connect(DB_PATH)
    jobs.ensure_job_table(con)
    print("[worker] waiting for jobs... (Ctrl+C to stop)", file=sys.stderr)

    while True:
        job = jobs.wait_for_next_job(con)
        run_one_job(con, job)
        time.sleep(0.5)  # brief pause so a burst of jobs doesn't hammer the CPU


if __name__ == "__main__":
    main()
