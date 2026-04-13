import sqlite3
import random
import string
from datetime import datetime
from typing import Optional
import os

DB_PATH = os.environ.get("DB_PATH", "contest.db")


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init():
    with _conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS participants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER UNIQUE NOT NULL,
                username TEXT DEFAULT '',
                anon_id TEXT UNIQUE NOT NULL,
                stage INTEGER DEFAULT 1,
                status TEXT DEFAULT 'active',
                registered_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                stage INTEGER NOT NULL,
                content TEXT,
                file_id TEXT,
                content_type TEXT DEFAULT 'text',
                accepted INTEGER DEFAULT NULL,
                submitted_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (telegram_id) REFERENCES participants(telegram_id)
            );
            CREATE TABLE IF NOT EXISTS contest_config (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            INSERT OR IGNORE INTO contest_config (key, value) VALUES ('current_stage', '1');
        """)


def _gen_anon_id():
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


def register_participant(telegram_id, username):
    anon_id = _gen_anon_id()
    with _conn() as conn:
        while conn.execute("SELECT 1 FROM participants WHERE anon_id=?", (anon_id,)).fetchone():
            anon_id = _gen_anon_id()
        conn.execute(
            "INSERT INTO participants (telegram_id, username, anon_id) VALUES (?, ?, ?)",
            (telegram_id, username, anon_id),
        )
    return anon_id


def get_participant(telegram_id):
    with _conn() as conn:
        row = conn.execute("SELECT * FROM participants WHERE telegram_id=?", (telegram_id,)).fetchone()
        return dict(row) if row else None


def get_participant_by_anon(anon_id):
    with _conn() as conn:
        row = conn.execute("SELECT * FROM participants WHERE anon_id=?", (anon_id.upper(),)).fetchone()
        return dict(row) if row else None


def get_all_participants():
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM participants ORDER BY registered_at DESC").fetchall()
        return [dict(r) for r in rows]


def get_active_participants():
    with _conn() as conn:
        rows = conn.execute("SELECT * FROM participants WHERE status='active'").fetchall()
        return [dict(r) for r in rows]


def count_participants():
    with _conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM participants").fetchone()[0]


def count_active():
    with _conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM participants WHERE status='active'").fetchone()[0]


def get_current_stage():
    with _conn() as conn:
        row = conn.execute("SELECT value FROM contest_config WHERE key='current_stage'").fetchone()
        return int(row[0]) if row else 1


def advance_stage():
    new_stage = get_current_stage() + 1
    with _conn() as conn:
        conn.execute("UPDATE contest_config SET value=? WHERE key='current_stage'", (str(new_stage),))
        conn.execute("UPDATE participants SET stage=? WHERE status='active'", (new_stage,))
    return new_stage


def save_submission(telegram_id, stage, content, file_id, content_type):
    with _conn() as conn:
        cursor = conn.execute(
            "INSERT INTO submissions (telegram_id, stage, content, file_id, content_type) VALUES (?, ?, ?, ?, ?)",
            (telegram_id, stage, content, file_id, content_type),
        )
        return cursor.lastrowid


def has_submitted(telegram_id, stage):
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM submissions WHERE telegram_id=? AND stage=? AND accepted IS NOT 0",
            (telegram_id, stage),
        ).fetchone()
        return row is not None


def get_submissions_by_participant(telegram_id):
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM submissions WHERE telegram_id=? ORDER BY submitted_at DESC", (telegram_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_pending_submissions():
    with _conn() as conn:
        rows = conn.execute(
            """SELECT s.*, p.anon_id FROM submissions s
               JOIN participants p ON s.telegram_id = p.telegram_id
               WHERE s.accepted IS NULL ORDER BY s.submitted_at ASC"""
        ).fetchall()
        return [dict(r) for r in rows]


def update_submission_status(sub_id, accepted):
    with _conn() as conn:
        conn.execute("UPDATE submissions SET accepted=? WHERE id=?", (1 if accepted else 0, sub_id))
        row = conn.execute(
            """SELECT s.*, p.telegram_id, p.anon_id FROM submissions s
               JOIN participants p ON s.telegram_id = p.telegram_id WHERE s.id=?""",
            (sub_id,),
        ).fetchone()
        return dict(row) if row else None


def eliminate_participant(anon_id):
    with _conn() as conn:
        row = conn.execute("SELECT * FROM participants WHERE anon_id=?", (anon_id.upper(),)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE participants SET status='eliminated' WHERE anon_id=?", (anon_id.upper(),))
        return dict(row)


def get_participants_without_submission(stage):
    with _conn() as conn:
        rows = conn.execute(
            """SELECT p.* FROM participants p
               WHERE p.status = 'active'
               AND p.telegram_id NOT IN (
                   SELECT DISTINCT telegram_id FROM submissions
                   WHERE stage = ? AND (accepted = 1 OR accepted IS NULL)
               )""",
            (stage,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_stats():
    with _conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM participants").fetchone()[0]
        active = conn.execute("SELECT COUNT(*) FROM participants WHERE status='active'").fetchone()[0]
        eliminated = conn.execute("SELECT COUNT(*) FROM participants WHERE status='eliminated'").fetchone()[0]
        stage = get_current_stage()
        sub_current = conn.execute("SELECT COUNT(*) FROM submissions WHERE stage=?", (stage,)).fetchone()[0]
        total_subs = conn.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
        accepted = conn.execute("SELECT COUNT(*) FROM submissions WHERE accepted=1").fetchone()[0]
        rejected = conn.execute("SELECT COUNT(*) FROM submissions WHERE accepted=0").fetchone()[0]
        pending = conn.execute("SELECT COUNT(*) FROM submissions WHERE accepted IS NULL").fetchone()[0]
        return {
            "total": total, "active": active, "eliminated": eliminated,
            "current_stage": stage, "submissions_current": sub_current,
            "total_submissions": total_subs, "accepted": accepted,
            "rejected": rejected, "pending": pending,
        }


class _DB:
    init = staticmethod(init)
    register_participant = staticmethod(register_participant)
    get_participant = staticmethod(get_participant)
    get_participant_by_anon = staticmethod(get_participant_by_anon)
    get_all_participants = staticmethod(get_all_participants)
    get_active_participants = staticmethod(get_active_participants)
    count_participants = staticmethod(count_participants)
    count_active = staticmethod(count_active)
    get_current_stage = staticmethod(get_current_stage)
    advance_stage = staticmethod(advance_stage)
    save_submission = staticmethod(save_submission)
    has_submitted = staticmethod(has_submitted)
    get_submissions_by_participant = staticmethod(get_submissions_by_participant)
    get_pending_submissions = staticmethod(get_pending_submissions)
    update_submission_status = staticmethod(update_submission_status)
    eliminate_participant = staticmethod(eliminate_participant)
    get_participants_without_submission = staticmethod(get_participants_without_submission)
    get_stats = staticmethod(get_stats)

db = _DB()