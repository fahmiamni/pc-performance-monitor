import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at REAL NOT NULL,
    ended_at REAL,
    source TEXT NOT NULL,
    source_id TEXT,
    hostname TEXT
);

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    ts REAL NOT NULL,
    cpu REAL,
    cpu_cores TEXT,
    mem_used REAL,
    mem_total REAL,
    mem_percent REAL,
    swap_percent REAL,
    disk_used REAL,
    disk_total REAL,
    disk_percent REAL,
    disk_read REAL,
    disk_write REAL,
    net_sent REAL,
    net_recv REAL,
    procs INTEGER,
    temps TEXT,
    fans TEXT,
    powers TEXT
);

CREATE INDEX IF NOT EXISTS idx_samples_session_ts ON samples(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
"""

VALUE_COLUMNS = (
    "cpu", "cpu_cores", "mem_used", "mem_total", "mem_percent", "swap_percent",
    "disk_used", "disk_total", "disk_percent", "disk_read", "disk_write",
    "net_sent", "net_recv", "procs", "temps", "fans", "powers",
)

JSON_COLUMNS = ("cpu_cores", "temps", "fans", "powers")


class Database:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(samples)")}
        for col in ("temps", "fans", "powers"):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE samples ADD COLUMN {col} TEXT")

    def _exec(self, sql, params=(), fetch=None):
        with self.lock:
            cur = self.conn.execute(sql, params)
            if fetch == "all":
                rows = cur.fetchall()
                self.conn.commit()
                return rows
            if fetch == "one":
                row = cur.fetchone()
                self.conn.commit()
                return row
            self.conn.commit()
            return cur.lastrowid

    def create_session(self, source, source_id=None, hostname=None):
        return self._exec(
            "INSERT INTO sessions (started_at, source, source_id, hostname) VALUES (?, ?, ?, ?)",
            (time_now(), source, source_id, hostname),
        )

    def end_session(self, session_id):
        self._exec("UPDATE sessions SET ended_at = ? WHERE id = ? AND ended_at IS NULL", (time_now(), session_id))

    def end_active_sessions_for_host(self, hostname):
        self._exec(
            "UPDATE sessions SET ended_at = ? WHERE hostname = ? AND ended_at IS NULL",
            (time_now(), hostname),
        )

    def end_active_sessions_by_source(self, source):
        self._exec(
            "UPDATE sessions SET ended_at = ? WHERE source = ? AND ended_at IS NULL",
            (time_now(), source),
        )

    def active_agent_session(self, source_id):
        return self._exec(
            "SELECT * FROM sessions WHERE source_id = ? AND ended_at IS NULL", (source_id,), fetch="one"
        )

    def latest_session(self):
        return self._exec("SELECT * FROM sessions ORDER BY started_at DESC LIMIT 1", fetch="one")

    def list_sessions(self):
        return self._exec(
            """
            SELECT s.*, COUNT(m.id) AS sample_count,
                   MIN(m.ts) AS first_ts, MAX(m.ts) AS last_ts
            FROM sessions s LEFT JOIN samples m ON m.session_id = s.id
            GROUP BY s.id
            ORDER BY s.started_at DESC
            """,
            fetch="all",
        )

    def insert_sample(self, session_id, metrics):
        cols = ["session_id", "ts"]
        vals = [session_id, time_now()]
        for col in VALUE_COLUMNS:
            v = metrics.get(col)
            if col in JSON_COLUMNS and v is not None and not isinstance(v, str):
                v = json.dumps(v)
            cols.append(col)
            vals.append(v)
        placeholders = ", ".join(["?"] * len(cols))
        self._exec(f"INSERT INTO samples ({', '.join(cols)}) VALUES ({placeholders})", vals)

    def latest_sample(self):
        return self._exec("SELECT * FROM samples ORDER BY ts DESC, id DESC LIMIT 1", fetch="one")

    def samples(self, session_ids, start=None, end=None):
        sql = "SELECT * FROM samples"
        where, params = [], []
        if session_ids is not None:
            if not session_ids:
                return []
            qmarks = ", ".join(["?"] * len(session_ids))
            where.append(f"session_id IN ({qmarks})")
            params.extend(session_ids)
        if start is not None:
            where.append("ts >= ?")
            params.append(start)
        if end is not None:
            where.append("ts <= ?")
            params.append(end)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY ts ASC, id ASC"
        return self._exec(sql, params, fetch="all")

    def session_by_id(self, session_id):
        return self._exec("SELECT * FROM sessions WHERE id = ?", (session_id,), fetch="one")


def time_now():
    return time.time()