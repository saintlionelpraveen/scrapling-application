"""
database.py — SQLite connection, schema, upsert, and auto-delete expired grants.
"""
import sqlite3
import os
import json
from datetime import datetime, date
from typing import Optional

DB_PATH = os.path.join(os.path.dirname(__file__), "grants.db")


def get_connection() -> sqlite3.Connection:
    """Return a connection to the SQLite database (creates it if needed)."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    """Create the grants table if it doesn't exist, and migrate schema if needed."""
    conn = get_connection()

    # Check if table exists
    cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='grants'")
    table_exists = cursor.fetchone() is not None

    if table_exists:
        # Check current schema
        schema = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='grants'").fetchone()
        schema_sql = schema[0] if schema else ""

        needs_rebuild = False

        if "UNIQUE(url, organization)" in schema_sql:
            # Old constraint — needs migration
            needs_rebuild = True
        elif "UNIQUE(organization, source_url)" not in schema_sql:
            # Constraint missing entirely — needs rebuild
            needs_rebuild = True

        if needs_rebuild:
            # Backup data, rebuild table with correct schema
            conn.execute("ALTER TABLE grants RENAME TO grants_old")
            conn.execute("""
                CREATE TABLE grants (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    url          TEXT    NOT NULL,
                    organization TEXT    NOT NULL,
                    amount       TEXT,
                    country      TEXT,
                    deadline     TEXT,
                    status       TEXT    DEFAULT 'Open',
                    source_url   TEXT    NOT NULL,
                    scraped_at   TEXT    NOT NULL,
                    UNIQUE(organization, source_url)
                )
            """)
            # Try to migrate existing data
            try:
                conn.execute("""
                    INSERT OR IGNORE INTO grants (url, organization, amount, country, deadline, status, source_url, scraped_at)
                    SELECT url, organization, amount, country, deadline, status, source_url, scraped_at FROM grants_old
                """)
            except Exception:
                pass  # Old table might have different columns
            conn.execute("DROP TABLE IF EXISTS grants_old")
            conn.commit()

    # Create fresh table if it doesn't exist
    conn.execute("""
        CREATE TABLE IF NOT EXISTS grants (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            url          TEXT    NOT NULL,
            organization TEXT    NOT NULL,
            amount       TEXT,
            country      TEXT,
            deadline     TEXT,
            status       TEXT    DEFAULT 'Open',
            source_url   TEXT    NOT NULL,
            scraped_at   TEXT    NOT NULL,
            UNIQUE(organization, source_url)
        )
    """)

    # ── Scrape History table ─────────────────────────────────
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scrape_history (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            source_url         TEXT    NOT NULL,
            pages_scraped      INTEGER NOT NULL DEFAULT 0,
            grants_found       INTEGER NOT NULL DEFAULT 0,
            extraction_method  TEXT    NOT NULL DEFAULT 'pattern-matching',
            ai_calls           INTEGER NOT NULL DEFAULT 0,
            prompt_tokens      INTEGER NOT NULL DEFAULT 0,
            completion_tokens  INTEGER NOT NULL DEFAULT 0,
            total_tokens       INTEGER NOT NULL DEFAULT 0,
            ai_details         TEXT    DEFAULT '[]',
            duration_sec       REAL    NOT NULL DEFAULT 0.0,
            errors             TEXT    DEFAULT '[]',
            created_at         TEXT    NOT NULL
        )
    """)

    conn.commit()
    conn.close()


def upsert_grant(grant: dict, source_url: str) -> None:
    """Insert a grant or update it if the organization+source already exists."""
    conn = get_connection()
    now = datetime.utcnow().isoformat()
    conn.execute("""
        INSERT INTO grants (url, organization, amount, country, deadline, status, source_url, scraped_at)
        VALUES (:url, :organization, :amount, :country, :deadline, :status, :source_url, :scraped_at)
        ON CONFLICT(organization, source_url) DO UPDATE SET
            url          = excluded.url,
            amount       = excluded.amount,
            country      = excluded.country,
            deadline     = excluded.deadline,
            status       = excluded.status,
            scraped_at   = excluded.scraped_at
    """, {
        "url": grant.get("url", source_url),
        "organization": grant.get("organization", "N/A"),
        "amount": grant.get("amount", "N/A"),
        "country": grant.get("country", "N/A"),
        "deadline": grant.get("deadline", "N/A"),
        "status": grant.get("status", "Open"),
        "source_url": source_url,
        "scraped_at": now,
    })
    conn.commit()
    conn.close()


def cleanup_expired() -> int:
    """Delete grants whose deadline has clearly passed (ISO dates only).

    Only removes rows where the deadline is a valid YYYY-MM-DD string
    that is in the past.  Non-ISO formats (e.g. '20-May-2026') are
    left alone so they are never incorrectly purged.
    """
    conn = get_connection()
    today = date.today().isoformat()
    cursor = conn.execute("""
        DELETE FROM grants
        WHERE deadline != 'N/A'
          AND deadline != ''
          AND deadline IS NOT NULL
          AND deadline GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
          AND date(deadline) < date(?)
    """, (today,))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


def get_all_grants() -> list[dict]:
    """Fetch all grants after cleaning up expired ones."""
    cleanup_expired()
    conn = get_connection()
    rows = conn.execute("SELECT * FROM grants ORDER BY scraped_at DESC").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def delete_grant(grant_id: int) -> bool:
    """Delete a single grant by ID."""
    conn = get_connection()
    cursor = conn.execute("DELETE FROM grants WHERE id = ?", (grant_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def clear_all_grants() -> int:
    """Delete all grants. Returns count of deleted rows."""
    conn = get_connection()
    cursor = conn.execute("DELETE FROM grants")
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


# ── Scrape History ───────────────────────────────────────────
def insert_scrape_history(source_url: str, metadata: dict) -> int:
    """Insert a scrape history record. Returns the new row ID."""
    conn = get_connection()
    now = datetime.utcnow().isoformat()
    ai = metadata.get("ai_usage", {})
    cursor = conn.execute("""
        INSERT INTO scrape_history
            (source_url, pages_scraped, grants_found, extraction_method,
             ai_calls, prompt_tokens, completion_tokens, total_tokens,
             ai_details, duration_sec, errors, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        source_url,
        metadata.get("pages_scraped", 0),
        metadata.get("total_grants_found", 0),
        metadata.get("extraction_method", "pattern-matching"),
        ai.get("calls", 0),
        ai.get("prompt_tokens", 0),
        ai.get("completion_tokens", 0),
        ai.get("total_tokens", 0),
        json.dumps(ai.get("details", [])),
        metadata.get("duration_sec", 0.0),
        json.dumps(metadata.get("errors", [])),
        now,
    ))
    row_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return row_id


def get_scrape_history() -> list[dict]:
    """Fetch all scrape history records, newest first."""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM scrape_history ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    results = []
    for row in rows:
        d = dict(row)
        # Parse JSON fields back
        try:
            d["ai_details"] = json.loads(d.get("ai_details") or "[]")
        except (json.JSONDecodeError, TypeError):
            d["ai_details"] = []
        try:
            d["errors"] = json.loads(d.get("errors") or "[]")
        except (json.JSONDecodeError, TypeError):
            d["errors"] = []
        results.append(d)
    return results


def delete_scrape_history(record_id: int) -> bool:
    """Delete a single scrape history record by ID."""
    conn = get_connection()
    cursor = conn.execute("DELETE FROM scrape_history WHERE id = ?", (record_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def clear_scrape_history() -> int:
    """Delete all scrape history. Returns count of deleted rows."""
    conn = get_connection()
    cursor = conn.execute("DELETE FROM scrape_history")
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


def get_history_stats() -> dict:
    """Aggregate stats across all scrape history."""
    conn = get_connection()
    row = conn.execute("""
        SELECT
            COUNT(*)              AS total_scrapes,
            COALESCE(SUM(grants_found), 0)       AS total_grants,
            COALESCE(SUM(pages_scraped), 0)       AS total_pages,
            COALESCE(SUM(ai_calls), 0)            AS total_ai_calls,
            COALESCE(SUM(prompt_tokens), 0)       AS total_prompt_tokens,
            COALESCE(SUM(completion_tokens), 0)   AS total_completion_tokens,
            COALESCE(SUM(total_tokens), 0)        AS total_tokens
        FROM scrape_history
    """).fetchone()
    conn.close()
    return dict(row) if row else {}

