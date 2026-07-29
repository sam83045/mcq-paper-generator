"""
The job queue.

What this file is for: whenever someone wants to run a slow task (like
scanning an uploaded PDF), we don't want the website to just sit there
waiting - that would freeze the page and time out. Instead we:

  1. Write a row into a "job" table saying "please do this task" (status:
     queued).
  2. A separate background program (worker.py) checks that table over and
     over, picks up the oldest queued job, and actually does the work.
  3. While it works, it updates the same row's status to "running", and
     when it's done, to "done" (or "failed" if something went wrong).
  4. The website just reads that table to show a live progress dashboard.
     It never runs the slow task itself.

This is deliberately simple: one shared SQLite table, no separate queue
software (no Redis, no Celery) - see docs/architecture.md section 4a for
why. Because only ONE worker process reads from this table, only one job
ever runs at a time. On this project that's a feature, not a limitation:
the GPU only has 4GB of memory, so we WANT jobs to run one after another,
never at the same time.
"""
import json
import sqlite3
import time


# Every job goes through these statuses, always in this order (except
# "failed", which can happen at any point if something goes wrong).
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"


# This gets added to the same questions.db database the rest of the app
# uses, so everything lives in one file.
JOB_TABLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS job (
  id INTEGER PRIMARY KEY,
  job_type TEXT NOT NULL,          -- e.g. "ingest" - what kind of task this is
  status TEXT NOT NULL DEFAULT 'queued',
  progress_message TEXT,           -- short human-readable status, e.g. "OCR page 3 of 8"
  payload TEXT,                    -- JSON blob with whatever the task needs (e.g. file path)
  result TEXT,                     -- JSON blob with the outcome, filled in once done
  error_message TEXT,              -- filled in if the job failed
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  started_at TEXT,
  finished_at TEXT
);

CREATE INDEX IF NOT EXISTS ix_job_status ON job(status);
"""


def ensure_job_table(con: sqlite3.Connection) -> None:
    """Make sure the job table exists. Safe to call every time the app starts."""
    con.executescript(JOB_TABLE_SCHEMA)
    con.commit()


def create_job(con: sqlite3.Connection, job_type: str, payload: dict) -> int:
    """Add a new job to the queue. Returns the new job's id.

    The job starts life as "queued" - the worker process will pick it up
    the next time it checks the table.
    """
    cur = con.execute(
        "INSERT INTO job(job_type, status, payload) VALUES (?, ?, ?)",
        (job_type, STATUS_QUEUED, json.dumps(payload)),
    )
    con.commit()
    return cur.lastrowid


def get_next_queued_job(con: sqlite3.Connection):
    """Find the oldest job that's still waiting to be run, if any.

    Returns a sqlite3.Row, or None if the queue is empty. The worker calls
    this in a loop to find its next task.
    """
    return con.execute(
        "SELECT * FROM job WHERE status = ? ORDER BY id ASC LIMIT 1",
        (STATUS_QUEUED,),
    ).fetchone()


def mark_running(con: sqlite3.Connection, job_id: int) -> None:
    """The worker calls this the moment it starts working on a job."""
    con.execute(
        "UPDATE job SET status = ?, started_at = datetime('now') WHERE id = ?",
        (STATUS_RUNNING, job_id),
    )
    con.commit()


def update_progress(con: sqlite3.Connection, job_id: int, message: str) -> None:
    """Post a short status update while a job is still running, e.g. so the
    dashboard can show 'OCR page 3 of 8' instead of just a spinner."""
    con.execute(
        "UPDATE job SET progress_message = ? WHERE id = ?", (message, job_id)
    )
    con.commit()


def mark_done(con: sqlite3.Connection, job_id: int, result: dict) -> None:
    """The worker calls this after a job finishes successfully."""
    con.execute(
        "UPDATE job SET status = ?, result = ?, finished_at = datetime('now')"
        " WHERE id = ?",
        (STATUS_DONE, json.dumps(result), job_id),
    )
    con.commit()


def mark_failed(con: sqlite3.Connection, job_id: int, error_message: str) -> None:
    """The worker calls this if a job blew up partway through."""
    con.execute(
        "UPDATE job SET status = ?, error_message = ?, finished_at = datetime('now')"
        " WHERE id = ?",
        (STATUS_FAILED, error_message, job_id),
    )
    con.commit()


def list_jobs(con: sqlite3.Connection, limit: int = 50):
    """Newest jobs first - what the dashboard page displays."""
    return con.execute(
        "SELECT * FROM job ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()


def wait_for_next_job(con: sqlite3.Connection, poll_seconds: float = 1.0):
    """Block until a queued job shows up, then return it.

    This is what the worker's main loop uses so it isn't burning CPU
    constantly - it just checks the table once a second.
    """
    while True:
        job = get_next_queued_job(con)
        if job is not None:
            return job
        time.sleep(poll_seconds)
