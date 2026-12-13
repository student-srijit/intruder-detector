"""Learn-normal anomaly detection: no zones needed.

Each camera learns what "normal" looks like from its own footage:
  * WHERE people normally stand/walk (a 16x12 floor heatmap, split into six 4-hour parts of the day),
  * WHEN people are normally there (share of activity per time of day),
  * HOW FAST they normally move (body-heights per second; running is far above walking).
After the learning period the camera is *armed* and flags what does not fit:
  unusual_location   a person where nobody has been during the learned normal
  unusual_time       activity at a time of day that is almost never active (needs >= 24 h of learning)
  unusual_speed      sudden fast movement (running)
Safeguards: anomalies are never learned as normal; a person you mark "false alarm" teaches the model; a camera that sees no
people simply stays in "learning" until it has seen enough. The model is a small JSON file that survives restarts.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np

from .rules import Event

GW, GH, NB = 16, 12, 6            # heatmap size, and 6 parts of the day (4 hours each)
SPEED_BINS, SPEED_STEP = 40, 0.25  # speed histogram: 0 .. 10 body-heights/s


def _bucket(wall: datetime) -> int:
    return wall.hour // 4


class Baseline:
    def __init__(self, cfg, name: str, path: str | None = None):
        self.cfg, self.name = cfg, name
        self.path = path
        self._lock = threading.Lock()
        self.grid = np.zeros((NB, GH, GW), np.float64)      # person-seconds per part of day / cell
        self.G = np.zeros((GH, GW), np.float64)             # the same, all day
        self.hours = np.zeros(NB, np.float64)               # person-seconds per part of day
        self.speeds = np.zeros(SPEED_BINS, np.float64)
        self.state = "off"                                   # off | learning | armed
        self.minutes = 0.0                                   # length of the learning session
        self.elapsed = 0.0                                   # seconds of camera time in the current learning session
        self.learned_s = 0.0                                 # ... and in all sessions together (the time-of-day model needs a day)
        self.started: str | None = None
        self.armed_at: str | None = None
        self._last_t: float | None = None
        self._hist: dict = {}                                # track -> recent (t, x, y, box height) in pixels
        self._novel_since: dict = {}
        self._fast_since: dict = {}
        self._cool: dict = {}                                # (kind, track) -> t when it may fire again
        self._cool_cam: dict = {}
        self._quiet_until: dict = {}                         # track -> t: do not learn from a track that was flagged
        self._last_save = time.monotonic()
        self._dirty = False
        if path and os.path.isfile(path):
            self._load()

    # ---------- control ----------
    def start_learning(self, minutes: float):
        with self._lock:
            self.state, self.minutes, self.elapsed = "learning", max(1.0, float(minutes)), 0.0
            self.started = datetime.now().isoformat(timespec="seconds")
            self.armed_at = None
            self._dirty = True

    def stop_learning(self):
        """Arm now with whatever has been learned (if enough was seen), else switch off."""
        with self._lock:
            if self.G.sum() >= self.cfg.baseline_min_seconds:
                self._arm()
            else:
                self.state = "off"
            self._dirty = True

    def reset(self):
        with self._lock:
            self.grid[:] = 0
            self.G[:] = 0
            self.hours[:] = 0
            self.speeds[:] = 0
            self.state, self.elapsed, self.learned_s, self.started, self.armed_at = "off", 0.0, 0.0, None, None
            self._hist.clear()
            self._dirty = True

    def _arm(self):
        self.state = "armed"
        self.armed_at = datetime.now().isoformat(timespec="seconds")

    # ---------- the per-frame step ----------
    def observe(self, tracks, t: float, wall: datetime, size, flagged=()) -> list:
        """Called for every analysed frame. Returns anomaly Events (possibly none)."""
        if self.state == "off" or not self.cfg.anomaly_enabled:
            return []
        W, H = size
        out: list = []
        with self._lock:
            dt = 0.0 if self._last_t is None else min(0.5, max(0.0, t - self._last_t))
            self._last_t = t
            learning = self.state == "learning"
            if learning:
                self.elapsed += dt
                self.learned_s += dt
            b = _bucket(wall)
            live = set()
            for tr in tracks:
                tid = tr.track_id
                live.add(tid)
                x, y = tr.anchor
                cx, cy = min(GW - 1, max(0, int(x / W * GW))), min(GH - 1, max(0, int(y / H * GH)))
                spd = self._speed(tr, t, W, H)
                anomalous = False
                if not learning:
                    for ev in self._check(tr, tid, t, wall, b, cx, cy, spd, W, H):
                        out.append(ev)
                        anomalous = True
                        self._quiet_until[tid] = t + 30.0
                if anomalous or tid in flagged or t < self._quiet_until.get(tid, 0.0):
                    continue                                   # never learn an anomaly (or a flagged person) as normal
                if not learning and self._near(cx, cy) < 2.0:
                    continue                                   # a never-visited spot stays unusual however long somebody lingers
                w = dt if learning else dt * 0.25              # armed: adapt slowly to a changing site
                if w > 0:
                    self.grid[b, cy, cx] += w
                    self.G[cy, cx] += w
                    self.hours[b] += w
                    self._dirty = True
                if spd is not None:
                    self.speeds[min(SPEED_BINS - 1, int(spd / SPEED_STEP))] += 1.0 if learning else 0.25
            for d in (self._hist, self._novel_since, self._fast_since):
                for k in [k for k in d if k not in live]:
                    d.pop(k, None)
            if learning and self.elapsed >= self.minutes * 60 and self.G.sum() >= self.cfg.baseline_min_seconds:
                self._arm()                                    # time is up AND enough people were seen
            self._maybe_save()
        return out

    # ---------- detection ----------
    def _speed(self, tr, t, W, H):
        """Body-heights per second over ~1 s, or None when it cannot be measured (box cut by the frame edge, too short)."""
        x1, y1, x2, y2 = tr.xyxy
        tid = tr.track_id
        if x1 <= 2 or y1 <= 2 or x2 >= W - 2 or y2 >= H - 2:
            self._hist.pop(tid, None)
            return None
        ax, ay = tr.anchor
        h = self._hist.setdefault(tid, deque(maxlen=16))
        h.append((t, ax, ay, tr.height))
        old = next((s for s in h if 0.6 <= t - s[0] <= 1.6), None)
        if old is None:
            return None
        bh = max(20.0, (old[3] + tr.height) / 2)
        return math.hypot(ax - old[1], ay - old[2]) / bh / max(1e-3, t - old[0])

    def _near(self, cx: int, cy: int) -> float:
        """Learned person-seconds in the 3x3 cells around a spot."""
        return float(self.G[max(0, cy - 1):min(GH, cy + 2), max(0, cx - 1):min(GW, cx + 2)].sum())

    def _speed_limit(self) -> float:
        lim = self.cfg.run_speed
        n = self.speeds.sum()
        if n >= 60:                                            # a site where people run a lot (gym) tolerates more
            p95 = (int(np.searchsorted(np.cumsum(self.speeds), 0.95 * n)) + 1) * SPEED_STEP
            lim = max(lim, 1.5 * p95)
        return lim

    def _check(self, tr, tid, t, wall, b, cx, cy, spd, W, H) -> list:
        cfg, out = self.cfg, []
        T = float(self.G.sum())
        mature = T >= cfg.baseline_min_seconds
        tag = {"cell": [cx, cy], "bucket": b}
        # --- running ---
        if spd is not None and spd > self._speed_limit():
            self._fast_since.setdefault(tid, t)
            if t - self._fast_since[tid] >= 0.8 and self._ready(("speed", tid), t):
                out.append(self._event("unusual_speed", tr, wall, "medium",
                                       f"Person #{tid} is moving very fast ({spd:.1f} body-heights/s; walking is about 1): running?",
                                       dict(tag, kind="speed", speed=round(spd, 2)), t))
        else:
            self._fast_since.pop(tid, None)
        if not mature:
            return out
        # --- where ---
        near = self._near(cx, cy)
        loc_novel = near < 2.0 and near / T < 0.004
        # --- when ---
        time_ok = self.learned_s >= cfg.time_model_hours * 3600
        share_t = float(self.hours[b]) / T
        time_novel = bool(time_ok and share_t < 0.01)
        if loc_novel or time_novel:
            self._novel_since.setdefault(tid, t)
        else:
            self._novel_since.pop(tid, None)
        since = t - self._novel_since.get(tid, t)
        if loc_novel and since >= cfg.loc_seconds and self._ready(("loc", tid), t) and self._cam_ready("loc", t):
            why = f"nobody has been here during the learned normal ({near / T:.2%} of normal activity near this spot)"
            sev = "medium"
            if time_novel:
                why += f", and {b * 4:02d}:00-{b * 4 + 4:02d}:00 is almost never active"
                sev = "high"
            out.append(self._event("unusual_location", tr, wall, sev, f"Person #{tid}: {why}.",
                                   dict(tag, kind="location", share=round(near / T, 5)), t))
        elif time_novel and not loc_novel and since >= 3.0 and self._ready(("time", tid), t) and self._cam_ready("time", t, 300.0):
            out.append(self._event("unusual_time", tr, wall, "medium",
                                   f"Person #{tid}: activity at {b * 4:02d}:00-{b * 4 + 4:02d}:00 is rare here "
                                   f"({share_t:.1%} of normal activity).", dict(tag, kind="time", share=round(share_t, 5)), t))
        return out

    def _ready(self, key, t) -> bool:
        if t < self._cool.get(key, 0.0):
            return False
        self._cool[key] = t + 600.0                            # once per person (track) per 10 minutes
        return True

    def _cam_ready(self, kind, t, gap: float = 20.0) -> bool:
        if t < self._cool_cam.get(kind, 0.0):
            return False
        self._cool_cam[kind] = t + gap
        return True

    @staticmethod
    def _event(kind, tr, wall, sev, details, meta, t) -> Event:
        return Event(kind, tr.track_id, wall, None, sev, details, tr.xyxy, meta=meta)

    # ---------- human feedback ----------
    def teach(self, meta: dict):
        """A person marked an anomaly 'false alarm': that is normal after all."""
        if not meta:
            return
        with self._lock:
            b, kind = int(meta.get("bucket", 0)) % NB, meta.get("kind")
            T = float(self.G.sum()) or 1.0
            if kind == "location" and meta.get("cell"):
                cx, cy = meta["cell"]
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        yy, xx = cy + dy, cx + dx
                        if 0 <= yy < GH and 0 <= xx < GW:
                            self.grid[b, yy, xx] += 30.0
                            self.G[yy, xx] += 30.0
                            self.hours[b] += 30.0
            elif kind == "time":
                self.hours[b] += max(30.0, 0.03 * T)
            elif kind == "speed" and meta.get("speed"):
                self.speeds[min(SPEED_BINS - 1, int(float(meta["speed"]) / SPEED_STEP))] += 40.0
            self._dirty = True

    # ---------- status / heatmap ----------
    def status(self) -> dict:
        with self._lock:
            T = float(self.G.sum())
            need = self.minutes * 60
            prog = 1.0 if self.state == "armed" else (min(0.99, self.elapsed / need) if need else 0.0)
            if self.state == "learning" and self.elapsed >= need and T < self.cfg.baseline_min_seconds:
                prog = 0.99                                    # time is up but too few people were seen yet
            return {"state": self.state, "progress": round(prog, 3), "minutes": self.minutes,
                    "person_seconds": round(T, 1), "need_seconds": self.cfg.baseline_min_seconds,
                    "time_model": self.learned_s >= self.cfg.time_model_hours * 3600,
                    "started": self.started, "armed_at": self.armed_at,
                    "waiting_for_people": bool(self.state == "learning" and self.elapsed >= need and T < self.cfg.baseline_min_seconds)}

    def heat(self) -> list:
        """12x16 grid, 0..1: how normal each spot is (sqrt-scaled so rare paths still show)."""
        with self._lock:
            g = self.G.copy()
        m = g.max()
        return np.round(np.sqrt(g / m), 2).tolist() if m > 0 else g.tolist()

    # ---------- persistence ----------
    def _maybe_save(self):
        if self.path and self._dirty and time.monotonic() - self._last_save > 60:
            self._save_locked()

    def save(self):
        with self._lock:
            self._save_locked()

    def _save_locked(self):
        self._last_save, self._dirty = time.monotonic(), False
        if not self.path:
            return
        data = {"v": 1, "state": self.state, "minutes": self.minutes, "elapsed": self.elapsed, "learned_s": self.learned_s, "started": self.started,
                "armed_at": self.armed_at, "grid": np.round(self.grid, 2).tolist(), "hours": self.hours.round(2).tolist(),
                "speeds": self.speeds.round(2).tolist()}
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
        except OSError as e:
            print(f"[baseline] {self.name}: could not save ({e.__class__.__name__})")

    def _load(self):
        try:
            d = json.load(open(self.path, encoding="utf-8"))
            self.grid = np.array(d["grid"], np.float64).reshape(NB, GH, GW)
            self.G = self.grid.sum(0)
            self.hours = np.array(d["hours"], np.float64)
            self.speeds = np.array(d["speeds"], np.float64)
            self.state, self.minutes = d.get("state", "off"), float(d.get("minutes", 0))
            self.elapsed, self.started, self.armed_at = float(d.get("elapsed", 0)), d.get("started"), d.get("armed_at")
            self.learned_s = float(d.get("learned_s", self.elapsed))
        except Exception as e:  # noqa: BLE001
            print(f"[baseline] {self.name}: ignoring unreadable baseline file ({e.__class__.__name__})")


def baseline_path(cfg, name: str) -> str | None:
    d = getattr(cfg, "baseline_dir", "")
    return os.path.join(d, re.sub(r"[^\w.-]+", "_", name) + ".json") if d else None
