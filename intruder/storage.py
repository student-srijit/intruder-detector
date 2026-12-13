"""SQLite event log + camera health (thread-safe: many camera threads write, the dashboard reads)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    type TEXT NOT NULL,
    track_id INTEGER,
    zone TEXT,
    severity TEXT,
    details TEXT,
    snapshot TEXT,
    ai_threat TEXT,
    ai_description TEXT,
    alerted INTEGER DEFAULT 0,
    review TEXT DEFAULT 'pending',     -- pending | real | false_alarm  (human-in-the-loop)
    camera TEXT DEFAULT '',
    clip TEXT,                         -- evidence video of the incident (mp4)
    report TEXT,                       -- incident report (pdf)
    meta TEXT                          -- json: movement path, frame size ...
);
CREATE TABLE IF NOT EXISTS cameras (
    name TEXT PRIMARY KEY,
    source TEXT,                        -- credentials masked
    status TEXT,                        -- online | offline | done
    fps REAL,
    reconnects INTEGER DEFAULT 0,
    last_frame_age REAL,
    updated TEXT
);
"""


class EventStore:
    def __init__(self, out_dir: str):
        os.makedirs(out_dir, exist_ok=True)
        self.path = os.path.join(out_dir, "events.db")
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=15)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(events)")}
        if "camera" not in cols:   # DB created by an older version
            self._conn.execute("ALTER TABLE events ADD COLUMN camera TEXT DEFAULT ''")
        for col in ("clip", "report", "meta"):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
        self._conn.commit()

    def add(self, ev) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events (ts,type,track_id,zone,severity,details,snapshot,camera,meta) VALUES (?,?,?,?,?,?,?,?,?)",
                (ev.ts.isoformat(timespec="seconds"), ev.type, ev.track_id, ev.zone,
                 ev.severity, ev.details, ev.snapshot_path, getattr(ev, "camera", ""),
                 json.dumps(getattr(ev, "meta", None) or {})))
            self._conn.commit()
            return cur.lastrowid

    def update_ai(self, event_id: int, threat: str, description: str):
        with self._lock:
            self._conn.execute("UPDATE events SET ai_threat=?, ai_description=? WHERE id=?",
                               (threat, description, event_id))
            self._conn.commit()

    def mark_alerted(self, event_id: int):
        with self._lock:
            self._conn.execute("UPDATE events SET alerted=1 WHERE id=?", (event_id,))
            self._conn.commit()

    def get(self, event_id: int):
        with self._lock:
            cur = self._conn.execute("SELECT * FROM events WHERE id=?", (event_id,))
            cols = [c[0] for c in cur.description]
            row = cur.fetchone()
        return dict(zip(cols, row)) if row else None

    def set_clip(self, event_ids, clip: str):
        with self._lock:
            self._conn.executemany("UPDATE events SET clip=? WHERE id=?", [(clip, i) for i in event_ids])
            self._conn.commit()

    def set_report(self, event_ids, report: str):
        with self._lock:
            self._conn.executemany("UPDATE events SET report=? WHERE id=?", [(report, i) for i in event_ids])
            self._conn.commit()

    def around(self, camera: str, ts_iso: str, seconds: float = 60.0) -> list:
        """Events of one camera within +-seconds of a time (the incident timeline)."""
        t = datetime.fromisoformat(ts_iso)
        a, b = (t - timedelta(seconds=seconds)).isoformat(timespec="seconds"), (t + timedelta(seconds=seconds)).isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute("SELECT * FROM events WHERE camera=? AND ts BETWEEN ? AND ? ORDER BY ts, id", (camera, a, b))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def all(self) -> list:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM events ORDER BY id DESC")
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def recent(self, limit: int = 40) -> list:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
            cols = [c[0] for c in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    def totals(self) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(alerted),0), COALESCE(SUM(ai_threat IS NOT NULL AND alerted=0),0), "
                "COALESCE(SUM(review='real'),0), COALESCE(SUM(review='false_alarm'),0) FROM events").fetchone()
        return {"events": row[0], "alerted": row[1], "suppressed": row[2], "real": row[3], "false_alarm": row[4]}

    def set_review(self, event_id: int, review: str):
        if review not in ("pending", "real", "false_alarm"):
            raise ValueError(review)
        with self._lock:
            self._conn.execute("UPDATE events SET review=? WHERE id=?", (review, event_id))
            self._conn.commit()

    def delete_camera(self, name: str):
        with self._lock:
            self._conn.execute("DELETE FROM cameras WHERE name=?", (name,))
            self._conn.commit()

    # ---------- camera health ----------
    def upsert_camera(self, name: str, source: str, status: str, fps: float, reconnects: int, last_frame_age: float):
        age = None if last_frame_age == float("inf") else round(last_frame_age, 1)
        with self._lock:
            self._conn.execute(
                "INSERT INTO cameras (name,source,status,fps,reconnects,last_frame_age,updated) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET source=excluded.source,status=excluded.status,fps=excluded.fps,"
                "reconnects=excluded.reconnects,last_frame_age=excluded.last_frame_age,updated=excluded.updated",
                (name, source, status, round(fps, 1), reconnects, age, datetime.now().isoformat(timespec="seconds")))
            self._conn.commit()

    # ---------- retention ----------
    def purge_older_than(self, days: int) -> list:
        """Delete events older than `days` (except ones a human confirmed as real). Returns snapshot paths to remove."""
        if days <= 0:
            return []
        cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, snapshot, clip, report FROM events WHERE ts < ? AND review != 'real'", (cutoff,)).fetchall()
            if rows:
                self._conn.executemany("DELETE FROM events WHERE id=?", [(r[0],) for r in rows])
                self._conn.commit()
        return [f for r in rows for f in (r[1], r[2], r[3]) if f]

    def close(self):
        with self._lock:
            self._conn.close()
