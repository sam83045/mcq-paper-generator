"""
Exact-match duplicate detection.

Practice books reuse the same questions across different papers constantly
(see CLAUDE.md's priorities list, item 5). This file catches the EASY case:
a question that is, character-for-character (after normalizing), identical
to one already sitting in the bank. If someone uploads the same paper twice,
or two different papers happen to share a question word-for-word, this is
what flags it as "100% match with existing" instead of silently creating a
duplicate row.

This is deliberately narrow. A *reworded* version of the same question (same
meaning, different wording) will NOT be caught here - that needs semantic
similarity (embeddings), which is a separate, bigger piece of work already
on the roadmap (docs/architecture.md, CLAUDE.md priority 5). Don't try to
make this fuzzy; keep it doing one simple thing well.
"""
import hashlib
import sqlite3


DEDUP_COLUMNS_SCHEMA = """
ALTER TABLE question ADD COLUMN content_hash TEXT;
"""

# A second statement, since SQLite's ALTER TABLE only adds one column at a
# time and we need two new columns.
DEDUP_COLUMNS_SCHEMA_2 = """
ALTER TABLE question ADD COLUMN duplicate_of_id INTEGER REFERENCES question(id);
"""


def ensure_dedup_columns(con: sqlite3.Connection) -> None:
    """Add the two columns this module needs to the `question` table, if
    they aren't already there. Safe to call every time the app starts -
    mvp/qbank/db.py's schema doesn't know about these columns (they're a
    platform-only addition), so we can't just rely on CREATE TABLE IF NOT
    EXISTS the way db.py does for brand-new tables.
    """
    existing = {row["name"] for row in con.execute("PRAGMA table_info(question)")}
    if "content_hash" not in existing:
        con.execute(DEDUP_COLUMNS_SCHEMA)
    if "duplicate_of_id" not in existing:
        con.execute(DEDUP_COLUMNS_SCHEMA_2)
    con.execute(
        "CREATE INDEX IF NOT EXISTS ix_question_content_hash ON question(content_hash)"
    )
    con.commit()


def content_hash(stem: str, options: list) -> str:
    """A short fingerprint of a question's text content. Two questions with
    the same stem and options (after whitespace/case normalization) get the
    same hash, regardless of which paper they came from or how they were
    OCR'd - two engines that both read a question correctly should agree on
    this hash even if their raw text differs in small formatting ways.
    """
    normalized = stem.strip().lower() + "|" + "|".join(o.strip().lower() for o in options)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def find_duplicate(con: sqlite3.Connection, content_hash_value: str, exclude_id: int):
    """Is there already a question in the bank with this exact content hash?
    Returns the existing question's id, or None. `exclude_id` is the
    question we just inserted - it will always hash-match itself, so we
    skip it.
    """
    row = con.execute(
        "SELECT id FROM question WHERE content_hash = ? AND id != ? LIMIT 1",
        (content_hash_value, exclude_id),
    ).fetchone()
    return row["id"] if row else None


def check_and_record(con: sqlite3.Connection, question_id: int, stem: str, options: list) -> bool:
    """Compute this question's hash, store it, and check for a duplicate.
    Returns True if a duplicate was found (and records which existing
    question it matches), False otherwise.
    """
    h = content_hash(stem, options)
    duplicate_id = find_duplicate(con, h, exclude_id=question_id)
    con.execute(
        "UPDATE question SET content_hash = ?, duplicate_of_id = ? WHERE id = ?",
        (h, duplicate_id, question_id),
    )
    return duplicate_id is not None
