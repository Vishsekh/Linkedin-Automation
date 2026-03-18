import sqlite3
from datetime import datetime, date

from config import DB_PATH


def _conn():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _migrate_db(con):
    """Add new columns to existing DB without losing data."""
    migrations = [
        "ALTER TABLE campaigns ADD COLUMN total_found INTEGER DEFAULT 0",
        "ALTER TABLE campaigns ADD COLUMN sent_count INTEGER DEFAULT 0",
        "ALTER TABLE campaigns ADD COLUMN skipped_count INTEGER DEFAULT 0",
        "ALTER TABLE campaigns ADD COLUMN error_count INTEGER DEFAULT 0",
        "ALTER TABLE campaigns ADD COLUMN paused INTEGER DEFAULT 0",
        "ALTER TABLE campaigns ADD COLUMN stop_requested INTEGER DEFAULT 0",
    ]
    for sql in migrations:
        try:
            con.execute(sql)
        except Exception:
            pass  # column already exists
    con.commit()


def init_db():
    con = _conn()
    cur = con.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            user_request TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'running',
            total_found INTEGER DEFAULT 0,
            sent_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            paused INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS people (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER NOT NULL,
            full_name TEXT,
            first_name TEXT,
            title TEXT,
            company TEXT,
            linkedin_url TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            message_sent TEXT,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (campaign_id) REFERENCES campaigns(id)
        );

        CREATE TABLE IF NOT EXISTS logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id INTEGER,
            person_id INTEGER,
            event TEXT NOT NULL,
            detail TEXT,
            timestamp TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS api_usage (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            service TEXT NOT NULL,
            called_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
    """)
    con.commit()
    _migrate_db(con)
    con.close()


def create_campaign(user_request: str) -> int:
    con = _conn()
    cur = con.cursor()
    cur.execute("INSERT INTO campaigns (user_request) VALUES (?)", (user_request,))
    con.commit()
    cid = cur.lastrowid
    con.close()
    return cid


def insert_person(campaign_id: int, name: str, title: str, company: str, linkedin_url: str) -> int:
    first_name = name.split()[0] if name else ""
    con = _conn()
    cur = con.cursor()
    cur.execute(
        "INSERT INTO people (campaign_id, full_name, first_name, title, company, linkedin_url) VALUES (?,?,?,?,?,?)",
        (campaign_id, name, first_name, title, company, linkedin_url),
    )
    con.commit()
    pid = cur.lastrowid
    con.close()
    return pid


def update_person_status(person_id: int, status: str, notes: str = None):
    con = _conn()
    cur = con.cursor()
    cur.execute("UPDATE people SET status=?, notes=? WHERE id=?", (status, notes, person_id))
    con.commit()
    con.close()


def save_message(person_id: int, message: str):
    con = _conn()
    cur = con.cursor()
    cur.execute("UPDATE people SET message_sent=? WHERE id=?", (message, person_id))
    con.commit()
    con.close()


def get_campaign_people(campaign_id: int) -> list[dict]:
    con = _conn()
    rows = con.execute("SELECT * FROM people WHERE campaign_id=?", (campaign_id,)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_all_campaigns() -> list[dict]:
    con = _conn()
    rows = con.execute("SELECT * FROM campaigns ORDER BY created_at DESC").fetchall()
    con.close()
    return [dict(r) for r in rows]


def log_event(campaign_id: int, person_id: int | None, event: str, detail: str = ""):
    con = _conn()
    con.execute(
        "INSERT INTO logs (campaign_id, person_id, event, detail) VALUES (?,?,?,?)",
        (campaign_id, person_id, event, detail),
    )
    con.commit()
    con.close()


def get_today_request_count() -> int:
    today = date.today().isoformat()
    con = _conn()
    cur = con.cursor()
    cur.execute("SELECT COUNT(*) FROM campaigns WHERE created_at >= ?", (today,))
    count = cur.fetchone()[0]
    con.close()
    return count


def update_campaign_status(campaign_id: int, status: str):
    con = _conn()
    con.execute("UPDATE campaigns SET status=? WHERE id=?", (status, campaign_id))
    con.commit()
    con.close()


def log_search_call():
    con = _conn()
    con.execute("INSERT INTO api_usage (service) VALUES ('linkup')")
    con.commit()
    con.close()


def get_previously_visited_urls() -> set:
    """Return all linkedin_urls from previous campaigns (any status except 'pending')."""
    con = _conn()
    rows = con.execute(
        "SELECT DISTINCT linkedin_url FROM people WHERE status != 'pending' AND linkedin_url IS NOT NULL"
    ).fetchall()
    con.close()
    return {r["linkedin_url"] for r in rows}


def get_monthly_search_count() -> int:
    first_of_month = date.today().replace(day=1).isoformat()
    con = _conn()
    cur = con.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM api_usage WHERE service='linkup' AND called_at >= ?",
        (first_of_month,),
    )
    count = cur.fetchone()[0]
    con.close()
    return count


def get_campaign_by_id(campaign_id: int) -> dict | None:
    con = _conn()
    row = con.execute("SELECT * FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
    con.close()
    return dict(row) if row else None


def update_campaign_total(campaign_id: int, total: int):
    con = _conn()
    con.execute("UPDATE campaigns SET total_found=? WHERE id=?", (total, campaign_id))
    con.commit()
    con.close()


def increment_campaign_stat(campaign_id: int, status: str):
    col = {"connected": "sent_count", "skipped": "skipped_count", "error": "error_count"}.get(status)
    if col:
        con = _conn()
        con.execute(f"UPDATE campaigns SET {col}={col}+1 WHERE id=?", (campaign_id,))
        con.commit()
        con.close()


def set_campaign_paused(campaign_id: int, paused: bool):
    con = _conn()
    con.execute("UPDATE campaigns SET paused=? WHERE id=?", (1 if paused else 0, campaign_id))
    con.commit()
    con.close()


def is_campaign_paused(campaign_id: int) -> bool:
    con = _conn()
    row = con.execute("SELECT paused FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
    con.close()
    return bool(row and row["paused"])


def request_campaign_stop(campaign_id: int):
    con = _conn()
    con.execute("UPDATE campaigns SET stop_requested=1, paused=0 WHERE id=?", (campaign_id,))
    con.commit()
    con.close()


def is_campaign_stop_requested(campaign_id: int) -> bool:
    con = _conn()
    row = con.execute("SELECT stop_requested FROM campaigns WHERE id=?", (campaign_id,)).fetchone()
    con.close()
    return bool(row and row["stop_requested"])


def get_daily_stats() -> list[dict]:
    """Daily connection counts for the last 30 days."""
    con = _conn()
    rows = con.execute("""
        SELECT date(created_at) as day, COUNT(*) as sent
        FROM people
        WHERE status = 'connected'
        GROUP BY date(created_at)
        ORDER BY day ASC
        LIMIT 30
    """).fetchall()
    con.close()
    return [dict(r) for r in rows]
