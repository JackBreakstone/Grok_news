-- SQLite schema for news_agent. Applied programmatically by Storage.migrate.
-- Kept as a migration file so the physical model is reviewable without reading Python.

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
