from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from news_agent.models import Statement

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    ext_number INTEGER,
    country TEXT,
    name TEXT NOT NULL,
    url TEXT,
    source_type TEXT,
    language TEXT,
    priority INTEGER,
    rss_url TEXT,
    enabled INTEGER,
    is_candidate INTEGER
);
CREATE TABLE IF NOT EXISTS persons (
    id INTEGER PRIMARY KEY,
    ext_number INTEGER,
    country_org TEXT,
    position TEXT,
    military_rank TEXT,
    full_name TEXT NOT NULL,
    gender TEXT,
    rank INTEGER,
    data_status TEXT,
    special_rank INTEGER,
    from_directory INTEGER
);
CREATE TABLE IF NOT EXISTS typical_positions (
    id INTEGER PRIMARY KEY,
    ext_number INTEGER,
    title TEXT,
    rank INTEGER,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS special_cases (
    id INTEGER PRIMARY KEY,
    ext_number TEXT,
    case_text TEXT,
    decision TEXT
);
CREATE TABLE IF NOT EXISTS events (
    event_key TEXT PRIMARY KEY,
    title TEXT,
    event_type TEXT,
    place TEXT,
    occasion TEXT,
    event_time TEXT
);
CREATE TABLE IF NOT EXISTS statements (
    statement_key TEXT PRIMARY KEY,
    event_key TEXT,
    bucket TEXT,
    person_rank INTEGER,
    resonance INTEGER,
    statement_time TEXT,
    is_archive INTEGER,
    material_type TEXT,
    reliability TEXT,
    author_label TEXT,
    payload TEXT NOT NULL,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS source_refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_key TEXT,
    source_name TEXT,
    url TEXT,
    published_at TEXT,
    hierarchy INTEGER,
    priority INTEGER,
    is_base INTEGER,
    raw_note TEXT
);
CREATE TABLE IF NOT EXISTS raw_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT,
    source_name TEXT,
    url TEXT,
    title TEXT,
    body TEXT,
    published_at TEXT,
    content_hash TEXT UNIQUE,
    fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT,
    finished_at TEXT,
    since_ts TEXT,
    until_ts TEXT,
    dry_run INTEGER,
    llm_mode TEXT,
    items_fetched INTEGER,
    statements_emitted INTEGER,
    status TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    statement_key TEXT,
    run_id INTEGER,
    field TEXT,
    old_value TEXT,
    new_value TEXT,
    reason TEXT,
    created_at TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Storage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if self.path.parent and str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(":memory:" if str(path) == ":memory:" else self.path)
        self.conn.row_factory = sqlite3.Row

    def migrate(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def sync_catalog(self, catalog) -> None:
        self.conn.execute("DELETE FROM sources")
        self.conn.execute("DELETE FROM persons")
        self.conn.execute("DELETE FROM typical_positions")
        self.conn.execute("DELETE FROM special_cases")
        for source in catalog.sources:
            self.conn.execute(
                """INSERT INTO sources
                (id, ext_number, country, name, url, source_type, language, priority, rss_url, enabled, is_candidate)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    source.id,
                    source.ext_number,
                    source.country,
                    source.name,
                    source.url,
                    source.source_type,
                    source.language,
                    source.priority,
                    source.rss_url,
                    int(source.enabled),
                    int(source.is_candidate),
                ),
            )
        for person in catalog.persons:
            self.conn.execute(
                """INSERT INTO persons
                (id, ext_number, country_org, position, military_rank, full_name, gender, rank, data_status, special_rank, from_directory)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    person.id,
                    person.ext_number,
                    person.country_org,
                    person.position,
                    person.military_rank,
                    person.full_name,
                    person.gender,
                    person.rank,
                    person.data_status,
                    person.special_rank,
                    int(person.from_directory),
                ),
            )
        for index, typical in enumerate(catalog.typical, start=1):
            self.conn.execute(
                "INSERT INTO typical_positions (id, ext_number, title, rank, notes) VALUES (?, ?, ?, ?, ?)",
                (index, typical.ext_number, typical.title, typical.rank, typical.notes),
            )
        for index, case in enumerate(catalog.specials, start=1):
            self.conn.execute(
                "INSERT INTO special_cases (id, ext_number, case_text, decision) VALUES (?, ?, ?, ?)",
                (index, case.ext_number, case.case, case.decision),
            )
        self.conn.commit()

    def start_run(self, since: datetime, until: datetime, dry_run: bool, llm_mode: str) -> int:
        cur = self.conn.execute(
            """INSERT INTO runs (started_at, since_ts, until_ts, dry_run, llm_mode, status)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (_now(), since.isoformat(), until.isoformat(), int(dry_run), llm_mode, "running"),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, items: int, statements: int, status: str, notes: str = "") -> None:
        self.conn.execute(
            """UPDATE runs SET finished_at=?, items_fetched=?, statements_emitted=?, status=?, notes=? WHERE id=?""",
            (_now(), items, statements, status, notes, run_id),
        )
        self.conn.commit()

    def save_raw(self, item_id: str, source_name: str, url: str, title: str, body: str, published_at: str | None) -> None:
        import hashlib

        digest = hashlib.sha256(f"{url}|{body}".encode()).hexdigest()
        self.conn.execute(
            """INSERT OR IGNORE INTO raw_items
            (item_id, source_name, url, title, body, published_at, content_hash, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (item_id, source_name, url, title, body, published_at, digest, _now()),
        )

    def get_statement(self, key: str) -> Statement | None:
        row = self.conn.execute("SELECT payload FROM statements WHERE statement_key=?", (key,)).fetchone()
        if not row:
            return None
        return Statement.model_validate_json(row["payload"])

    def count_statements(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) AS n FROM statements").fetchone()["n"])

    def save_statement(self, statement: Statement, run_id: int, updates: list[dict]) -> None:
        payload = statement.model_dump_json()
        existing = self.conn.execute(
            "SELECT statement_key FROM statements WHERE statement_key=?",
            (statement.statement_key,),
        ).fetchone()
        if existing:
            self.conn.execute(
                """UPDATE statements SET event_key=?, bucket=?, person_rank=?, resonance=?, statement_time=?,
                   is_archive=?, material_type=?, reliability=?, author_label=?, payload=?, updated_at=?
                   WHERE statement_key=?""",
                (
                    statement.event_key,
                    statement.bucket,
                    statement.person_rank,
                    statement.resonance,
                    statement.statement_time.isoformat() if statement.statement_time else None,
                    int(statement.is_archive),
                    statement.material_type,
                    statement.reliability,
                    statement.author_label,
                    payload,
                    _now(),
                    statement.statement_key,
                ),
            )
        else:
            self.conn.execute(
                """INSERT INTO statements
                (statement_key, event_key, bucket, person_rank, resonance, statement_time, is_archive,
                 material_type, reliability, author_label, payload, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    statement.statement_key,
                    statement.event_key,
                    statement.bucket,
                    statement.person_rank,
                    statement.resonance,
                    statement.statement_time.isoformat() if statement.statement_time else None,
                    int(statement.is_archive),
                    statement.material_type,
                    statement.reliability,
                    statement.author_label,
                    payload,
                    _now(),
                    _now(),
                ),
            )
        self.conn.execute("DELETE FROM source_refs WHERE statement_key=?", (statement.statement_key,))
        for ref in statement.refs:
            self.conn.execute(
                """INSERT INTO source_refs
                (statement_key, source_name, url, published_at, hierarchy, priority, is_base, raw_note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    statement.statement_key,
                    ref.source_name,
                    ref.url,
                    ref.published_at.isoformat() if ref.published_at else None,
                    ref.hierarchy,
                    ref.priority,
                    int(ref.is_base),
                    ref.note,
                ),
            )
        self.conn.execute(
            "INSERT OR REPLACE INTO events (event_key, title, event_type, place, occasion, event_time) VALUES (?, ?, ?, ?, ?, ?)",
            (
                statement.event_key,
                statement.event_title,
                statement.event_type,
                statement.event_place,
                statement.event_occasion,
                statement.statement_time.isoformat() if statement.statement_time else None,
            ),
        )
        for update in updates:
            self.conn.execute(
                """INSERT INTO updates (statement_key, run_id, field, old_value, new_value, reason, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    statement.statement_key,
                    run_id,
                    update.get("field"),
                    update.get("old_value"),
                    update.get("new_value"),
                    update.get("reason"),
                    _now(),
                ),
            )
        self.conn.commit()

    def count_updates(self, key: str) -> int:
        return int(
            self.conn.execute("SELECT COUNT(*) AS n FROM updates WHERE statement_key=?", (key,)).fetchone()["n"]
        )

    def close(self) -> None:
        self.conn.close()
