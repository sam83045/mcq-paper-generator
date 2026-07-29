"""
The website.

This is the part a person actually opens in their browser. Run it (from the
repo root, so qbank/ and app/ are both importable) with:

    uvicorn app.webapp.main:app --reload

It talks to the SAME questions.db file as the worker (worker.py), but it
never runs any slow OCR/GPU work itself - all it does is:

  - show a dashboard of jobs and their status (queued/running/done/failed)
  - let you click a button to add a new job to the queue

The actual work happens in worker.py, which must be running separately at
the same time for anything to actually get processed.

The dashboard page refreshes itself automatically every couple of seconds
using HTMX (a small JavaScript library that lets plain HTML "poll" a URL
and swap in the new content - no need to write custom JavaScript for it).
"""
import os
import uuid
from typing import List

from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from qbank import db, jobs

# This app is meant to be run from the repo root. data/ holds the platform's
# own live database and working files - separate from mvp/, which is frozen
# as a historical record of the original measured MVP run (see FINDINGS.md).
DB_PATH = "data/questions.db"
# Where uploaded files get saved, one subfolder per upload (a "batch" -
# see docs/architecture.md section 6: an upload can be several files at
# once, e.g. a handful of photographed pages, not just one PDF).
UPLOADS_DIR = "data/uploads"
# The old quick-test button - kept around as a convenient smoke test
# separate from the real upload form below.
SAMPLE_PDF = "mvp/sample.pdf"

app = FastAPI(title="Question Bank - Job Dashboard")

HERE = os.path.dirname(__file__)
TEMPLATES_DIR = os.path.join(HERE, "templates")
templates = Jinja2Templates(directory=TEMPLATES_DIR)

# htmx.min.js is downloaded once and served from disk (not a CDN) so the
# dashboard keeps working with no internet access - same "runs locally"
# rule the rest of this project follows.
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")


def get_db():
    """Open a connection to the shared database and make sure the job
    table exists. Called fresh on every request - SQLite connections are
    cheap to open, so we don't bother pooling them."""
    con = db.connect(DB_PATH)
    jobs.ensure_job_table(con)
    return con


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    """The main page: a list of jobs plus a button to start a new one."""
    con = get_db()
    job_rows = jobs.list_jobs(con)
    return templates.TemplateResponse(
        "dashboard.html", {"request": request, "jobs": job_rows}
    )


@app.get("/jobs-table", response_class=HTMLResponse)
def jobs_table(request: Request):
    """Just the job table, on its own - this is what HTMX polls every few
    seconds to refresh the dashboard without reloading the whole page."""
    con = get_db()
    job_rows = jobs.list_jobs(con)
    return templates.TemplateResponse(
        "_job_list.html", {"request": request, "jobs": job_rows}
    )


@app.post("/jobs/ingest", response_class=HTMLResponse)
def start_ingest_job(request: Request):
    """Quick-test button: queue up a new ingest job for the demo PDF, no
    upload needed. Handy for a fast smoke test that the queue -> worker ->
    dashboard loop still works, separate from the real upload form below.
    """
    con = get_db()
    jobs.create_job(
        con,
        job_type="ingest",
        payload={"file_paths": [SAMPLE_PDF], "engine": "rapidocr", "uploaded_by": "demo button"},
    )
    # Return the refreshed table so the new "queued" row shows up right away.
    job_rows = jobs.list_jobs(con)
    return templates.TemplateResponse(
        "_job_list.html", {"request": request, "jobs": job_rows}
    )


@app.post("/upload", response_class=HTMLResponse)
async def upload_files(
    request: Request,
    files: List[UploadFile] = File(...),
    uploaded_by: str = Form(...),
    engine: str = Form("rapidocr"),
):
    """Real upload form handler.

    Saves every uploaded file to its own batch folder, then queues ONE
    ingest job covering all of them together - an upload can be a single
    PDF or several photographed pages at once (see build_page_sequence()
    in qbank/ingest.py), but it's always processed as one logical document.
    """
    batch_id = uuid.uuid4().hex[:12]
    batch_dir = os.path.join(UPLOADS_DIR, batch_id)
    os.makedirs(batch_dir, exist_ok=True)

    saved_paths = []
    for uploaded in files:
        # os.path.basename() strips any directory components a browser or a
        # malicious client might sneak into the filename, so a saved file
        # can never land outside batch_dir.
        safe_name = os.path.basename(uploaded.filename)
        dest_path = os.path.join(batch_dir, safe_name)
        with open(dest_path, "wb") as f:
            f.write(await uploaded.read())
        saved_paths.append(dest_path)

    con = get_db()
    jobs.create_job(
        con,
        job_type="ingest",
        payload={"file_paths": saved_paths, "engine": engine, "uploaded_by": uploaded_by},
    )
    job_rows = jobs.list_jobs(con)
    return templates.TemplateResponse(
        "_job_list.html", {"request": request, "jobs": job_rows}
    )
