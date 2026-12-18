"""The Brain's database: one SQLite file, schema migrated in place."""
import json
import os
import sqlite3
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("CLIP_BRAIN_DIR") or os.path.join(HERE, "studio_data", "clip_brain")

SCHEMA = [
    # version 1
    """
    CREATE TABLE IF NOT EXISTS channels (
        id TEXT PRIMARY KEY, name TEXT, handle TEXT, followers INTEGER,
        is_creator INTEGER DEFAULT 0, discovered_via TEXT, first_seen REAL);
    CREATE TABLE IF NOT EXISTS shorts (
        id TEXT PRIMARY KEY, channel_id TEXT, title TEXT, description TEXT,
        upload_date TEXT, duration REAL, url TEXT, first_seen REAL, raw_path TEXT,
        detail_ok INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS metrics (
        video_id TEXT, taken_at REAL, views INTEGER, likes INTEGER, comments INTEGER,
        PRIMARY KEY (video_id, taken_at));
    CREATE TABLE IF NOT EXISTS sources (
        id TEXT PRIMARY KEY, channel_id TEXT, title TEXT, upload_date TEXT,
        duration REAL, url TEXT, kind TEXT, first_seen REAL);
    CREATE TABLE IF NOT EXISTS captions (
        video_id TEXT PRIMARY KEY, lang TEXT, kind TEXT, words_json TEXT,
        n_words INTEGER, fetched_at REAL, error TEXT);
    CREATE TABLE IF NOT EXISTS matches (
        short_id TEXT PRIMARY KEY, source_id TEXT, confidence REAL,
        segments_json TEXT, kept_seconds REAL, source_span REAL, cuts INTEGER,
        reordered INTEGER, speed REAL, notes TEXT, matched_at REAL);
    CREATE TABLE IF NOT EXISTS labels (
        short_id TEXT PRIMARY KEY, model TEXT, labels_json TEXT,
        cost_usd REAL, labeled_at REAL, error TEXT);
    CREATE TABLE IF NOT EXISTS patterns (
        id TEXT PRIMARY KEY, feature TEXT, value TEXT, claim TEXT,
        effect REAL, ci_low REAL, ci_high REAL, n_with INTEGER, n_without INTEGER,
        examples_json TEXT, counter_json TEXT, confidence TEXT, updated_at REAL);
    CREATE TABLE IF NOT EXISTS costs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, stage TEXT, model TEXT,
        units REAL, cost_usd REAL, at REAL);
    CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, stage TEXT, started REAL,
        finished REAL, ok INTEGER, detail TEXT);
    """,
    # version 2: our own posts and their numbers over time (the learning loop)
    """
    CREATE TABLE IF NOT EXISTS posts (
        id TEXT PRIMARY KEY, platform TEXT, url TEXT, video_id TEXT, title TEXT,
        campaign_id TEXT, posted_at REAL, first_seen REAL, job_id TEXT,
        clip_index INTEGER, predicted REAL, rules_json TEXT);
    CREATE TABLE IF NOT EXISTS post_metrics (
        post_id TEXT, taken_at REAL, age_hours REAL, views INTEGER, likes INTEGER,
        comments INTEGER, shares INTEGER, PRIMARY KEY (post_id, taken_at));
    """,
]


def path(*parts):
    os.makedirs(DATA_DIR, exist_ok=True)
    return os.path.join(DATA_DIR, *parts)


def connect(db_path=None):
    con = sqlite3.connect(db_path or path("brain.sqlite"), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    version = int(row["value"]) if row else 0
    for v in range(version, len(SCHEMA)):
        con.executescript(SCHEMA[v])
        con.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(v + 1),))
    con.commit()
    return con


def save_raw(kind, video_id, data):
    """Keep what a platform returned, exactly, once per day: raw data is
    never overwritten (a later fetch is another file)."""
    day = time.strftime("%Y-%m-%d")
    folder = path("raw", kind, day)
    os.makedirs(folder, exist_ok=True)
    safe = "".join(c for c in str(video_id) if c.isalnum() or c in "-_")[:64]
    out = os.path.join(folder, f"{safe}.json")
    if not os.path.exists(out):
        with open(out, "w") as f:
            json.dump(data, f)
    return out


def log_cost(con, stage, model, units, cost):
    con.execute("INSERT INTO costs (stage, model, units, cost_usd, at) VALUES (?,?,?,?,?)",
                (stage, model, units, cost, time.time()))


class Run:
    """``with Run(con, "collect"): ...`` records what ran and whether it finished."""

    def __init__(self, con, stage):
        self.con, self.stage = con, stage

    def __enter__(self):
        cur = self.con.execute("INSERT INTO runs (stage, started, ok) VALUES (?,?,0)",
                               (self.stage, time.time()))
        self.id = cur.lastrowid
        self.con.commit()
        self.detail = ""
        return self

    def __exit__(self, kind, err, tb):
        self.con.execute("UPDATE runs SET finished=?, ok=?, detail=? WHERE id=?",
                         (time.time(), int(kind is None),
                          (f"{kind.__name__}: {err}" if kind else self.detail)[:2000], self.id))
        self.con.commit()
        return False


def load_config():
    """studio_data/clip_brain/config.json, written with the defaults on first use."""
    cfg_path = path("config.json")
    defaults = {
        "lane": "TJR (Content Rewards campaign)",
        "creator_name": "TJR",
        "creator_channel_ids": ["UCGHBUXjDCeiIXNdKR0HUZnA"],
        "relevance_words": ["tjr"],
        "search_terms": ["TJR trading", "TJR trader", "tjrtrades", "TJR money",
                         "TJR day trading", "TJR clips"],
        "guest_searches": ["TJR interview", "TJR podcast"],
        "max_short_seconds": 90,
        "max_shorts": 400,
        "max_per_channel": 60,
        "min_clips_to_follow_channel": 3,
        "max_sources": 120,
        "min_age_days": 7,
        "max_age_days": 400,
    }
    try:
        with open(cfg_path) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        cfg = {}
    merged = {**defaults, **cfg}
    if merged != cfg:
        with open(cfg_path, "w") as f:
            json.dump(merged, f, indent=2)
    return merged
