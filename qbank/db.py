"""SQLite schema. Deliberately the same shape as the full design, not a
throwaway - the point of the MVP is to find out whether this schema is right.

Notable choices carried over from the design doc:
  * tags live in a facet table, never as columns on question
  * curriculum is a tree + many-to-many, with board AND year pinned
  * answers carry a source and a verified flag; generation filters on it
  * assets are files on disk referenced by content hash, never BLOBs
"""
import sqlite3
import json
import os

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS source_document (
  id INTEGER PRIMARY KEY,
  filename TEXT NOT NULL,
  title TEXT, board TEXT, grade INTEGER, medium TEXT,
  paper_name TEXT, page_count INTEGER,
  ingested_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS question (
  id INTEGER PRIMARY KEY,
  source_id INTEGER REFERENCES source_document(id),
  source_number INTEGER,
  page INTEGER,
  stem TEXT NOT NULL,
  qtype TEXT DEFAULT 'mcq4',
  grade INTEGER,
  subject TEXT,
  status TEXT DEFAULT 'raw',            -- raw | reviewed | approved
  answer_index INTEGER,                 -- 0-based
  answer_source TEXT,                   -- key_page | tick_mark | manual | none
  answer_verified INTEGER DEFAULT 0,
  difficulty TEXT,
  difficulty_source TEXT,               -- heuristic | position | empirical
  has_figure INTEGER DEFAULT 0,
  ocr_conf REAL,
  flags TEXT,                           -- JSON array; non-empty = needs review
  raw_text TEXT,
  taxonomy_version INTEGER DEFAULT 1,
  bbox TEXT
);

CREATE TABLE IF NOT EXISTS option (
  id INTEGER PRIMARY KEY,
  question_id INTEGER REFERENCES question(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset (
  id TEXT PRIMARY KEY,                  -- content hash
  path TEXT NOT NULL,
  question_id INTEGER REFERENCES question(id) ON DELETE CASCADE,
  bbox TEXT, area INTEGER
);

CREATE TABLE IF NOT EXISTS tag (
  id INTEGER PRIMARY KEY,
  facet TEXT NOT NULL,                  -- topic | skill | format | ...
  value TEXT NOT NULL,
  UNIQUE(facet, value)
);

CREATE TABLE IF NOT EXISTS question_tag (
  question_id INTEGER REFERENCES question(id) ON DELETE CASCADE,
  tag_id INTEGER REFERENCES tag(id),
  confidence REAL DEFAULT 1.0,
  tagged_by TEXT DEFAULT 'auto',        -- auto | human
  PRIMARY KEY (question_id, tag_id)
);

CREATE TABLE IF NOT EXISTS curriculum_node (
  id INTEGER PRIMARY KEY,
  parent_id INTEGER REFERENCES curriculum_node(id),
  board TEXT NOT NULL,
  year INTEGER NOT NULL,
  grade INTEGER, subject TEXT,
  node_type TEXT,                       -- chapter | unit | learning_outcome
  code TEXT, title TEXT NOT NULL, description TEXT
);

CREATE TABLE IF NOT EXISTS question_curriculum (
  question_id INTEGER REFERENCES question(id) ON DELETE CASCADE,
  node_id INTEGER REFERENCES curriculum_node(id),
  confidence REAL, mapped_by TEXT DEFAULT 'auto',
  PRIMARY KEY (question_id, node_id)
);

CREATE TABLE IF NOT EXISTS paper (
  id INTEGER PRIMARY KEY,
  name TEXT, blueprint TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS paper_question (
  paper_id INTEGER REFERENCES paper(id) ON DELETE CASCADE,
  question_id INTEGER REFERENCES question(id),
  position INTEGER,
  PRIMARY KEY (paper_id, question_id)
);

CREATE INDEX IF NOT EXISTS ix_q_status  ON question(status);
CREATE INDEX IF NOT EXISTS ix_q_subject ON question(subject);
CREATE INDEX IF NOT EXISTS ix_qt_tag    ON question_tag(tag_id);
"""


def connect(path="questions.db"):
    # If path is e.g. "data/questions.db" and data/ doesn't exist yet
    # (a brand new platform install, or the folder was just cleaned),
    # sqlite3.connect() fails outright rather than creating it - unlike a
    # bare filename in the current directory, which always works. Make sure
    # the parent folder exists first so this works the same either way.
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def upsert_tag(con, facet, value):
    con.execute("INSERT OR IGNORE INTO tag(facet,value) VALUES(?,?)", (facet, value))
    return con.execute("SELECT id FROM tag WHERE facet=? AND value=?",
                       (facet, value)).fetchone()["id"]


def insert_question(con, source_id, q, tags: dict, ocr_conf=None):
    cur = con.execute(
        """INSERT INTO question(source_id, source_number, page, stem, qtype, grade,
             subject, status, difficulty, difficulty_source, has_figure, ocr_conf,
             flags, raw_text, bbox)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (source_id, q.number, q.page, q.stem, tags.get("qtype", "mcq4"),
         tags.get("grade"), q.subject,
         "raw" if q.flags else "reviewed",
         tags.get("difficulty"), tags.get("difficulty_source"),
         1 if q.figures else 0, ocr_conf,
         json.dumps(q.flags), q.raw,
         json.dumps([q.x0, q.y0, q.x1, q.y1])),
    )
    qid = cur.lastrowid
    for i, o in enumerate(q.options):
        con.execute("INSERT INTO option(question_id, idx, text) VALUES(?,?,?)",
                    (qid, i, o))
    for f in q.figures:
        con.execute(
            "INSERT OR REPLACE INTO asset(id,path,question_id,bbox,area) VALUES(?,?,?,?,?)",
            (f["id"], f["path"], qid,
             json.dumps([f["x0"], f["y0"], f["x1"], f["y1"]]), f["area"]))
    for facet in ("topic", "skill"):
        for val in tags.get(facet, []) or []:
            tid = upsert_tag(con, facet, val)
            con.execute(
                "INSERT OR IGNORE INTO question_tag(question_id,tag_id,confidence,tagged_by)"
                " VALUES(?,?,?,'auto')", (qid, tid, tags.get("confidence", 0.6)))
    return qid
