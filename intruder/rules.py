"""Rule engine: turns per-frame tracks into security events.

Pure logic (no model, no GPU), so it is easy to unit-test.
Event types:
  restricted_zone   person's feet stayed inside a restricted zone
  loitering         person dwelled in a watch zone longer than loiter_seconds
  after_hours       person present during the configured off-hours window
  possible_fall     person's box has been lying-flat for fall_seconds
  unknown_person    emitted by the face module (see pipeline)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import cv2
import numpy as np


@dataclass
class Event:
    type: str
    track_id: int
    ts: datetime
    zone: Optional[str] = None
    severity: str = "medium"       # rule-based prior: low | medium | high
    details: str = ""
    xyxy: tuple = ()
    snapshot_path: Optional[str] = None
    ai_description: Optional[str] = None
    ai_threat: Optional[str] = None
    alerted: bool = False
    id: Optional[int] = None
    camera: str = ""              # which CCTV feed raised it
    meta: dict = field(default_factory=dict)   # movement path, frame size (for the incident report)


def _parse_hhmm(s: str):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def in_time_window(dt: datetime, start: str, end: str) -> bool:
    """True if dt's time-of-day is in [start, end), handling windows that wrap midnight."""
    now = dt.hour * 60 + dt.minute
    a, b = _parse_hhmm(start), _parse_hhmm(end)
    return (a <= now < b) if a <= b else (now >= a or now < b)


class RuleEngine:
    def __init__(self, cfg):
        self.cfg = cfg
        self._polys = {}   # (w, h) -> list of (zone, int32 polygon in px)
        self._enter = {}   # (track_id, zone) -> t first seen inside
        self._lying = {}   # track_id -> t first seen lying flat
        self._last_fired = {}  # (type, track_id, zone) -> t last event
        self._seen = {}    # track_id -> t last seen (for state cleanup)
        self._fired_entry = set()        # (track_id, zone) restricted events already fired this entry
        self._after_hours_fired = set()  # track ids already handled for after-hours
        self._after_hours_last = None    # t of the last after-hours event (camera-wide cooldown)

    # ---------- helpers ----------
    def _zones_px(self, w, h):
        key = (w, h)
        if key not in self._polys:
            self._polys[key] = [
                (z, (np.array(z.polygon, dtype=np.float32) * [w, h]).astype(np.int32))
                for z in self.cfg.zones
            ]
        return self._polys[key]

    @staticmethod
    def inside(poly: np.ndarray, pt) -> bool:
        return cv2.pointPolygonTest(poly, (float(pt[0]), float(pt[1])), False) >= 0

    def _cooldown_ok(self, key, t) -> bool:
        last = self._last_fired.get(key)
        if last is not None and (t - last) < self.cfg.event_cooldown:
            return False
        self._last_fired[key] = t
        return True

    def _cleanup(self, t):
        """Forget tracks not seen for 10s so state does not grow forever."""
        for k in [k for k, ts in self._last_fired.items() if t - ts > self.cfg.event_cooldown]:
            self._last_fired.pop(k, None)      # past its cooldown the entry no longer matters; keeps 24/7 memory flat
        stale = [tid for tid, ts in self._seen.items() if t - ts > 10.0]
        for tid in stale:
            self._seen.pop(tid, None)
            self._lying.pop(tid, None)
            self._after_hours_fired.discard(tid)
            for k in [k for k in self._enter if k[0] == tid]:
                self._enter.pop(k, None)
                self._fired_entry.discard(k)

    # ---------- main ----------
    def update(self, tracks, t: float, wall: datetime, frame_wh) -> list:
        """tracks: list[Track]; t: seconds (monotonic, e.g. video time); wall: datetime for time-of-day rules."""
        w, h = frame_wh
        zones = self._zones_px(w, h)
        events = []
        present = set()

        for tr in tracks:
            tid = tr.track_id
            present.add(tid)
            self._seen[tid] = t

            # --- zone rules ---
            for zone, poly in zones:
                key = (tid, zone.name)
                if self.inside(poly, tr.anchor):
                    t0 = self._enter.setdefault(key, t)
                    dwell = t - t0
                    if zone.kind == "restricted" and dwell >= self.cfg.zone_min_seconds:
                        if key not in self._fired_entry:   # once per entry ...
                            self._fired_entry.add(key)
                            # ... and at most once per cooldown per zone: a person hovering at the edge (or a tracker
                            # id switch) must not turn into a stream of alerts for what is one incident
                            if self._cooldown_ok(("restricted_zone", None, zone.name), t):
                                events.append(Event(
                                    "restricted_zone", tid, wall, zone.name, "high",
                                    f"Person #{tid} entered restricted zone '{zone.name}'", tr.xyxy))
                    elif zone.kind == "watch" and dwell >= self.cfg.loiter_seconds:
                        if self._cooldown_ok(("loitering", tid, zone.name), t):
                            events.append(Event(
                                "loitering", tid, wall, zone.name, "medium",
                                f"Person #{tid} loitering in '{zone.name}' for {dwell:.0f}s", tr.xyxy))
                else:
                    self._enter.pop(key, None)
                    self._fired_entry.discard(key)

            # --- after hours (once per track) ---
            if self.cfg.after_hours_enabled and tid not in self._after_hours_fired and in_time_window(
                    wall, self.cfg.after_hours_start, self.cfg.after_hours_end):
                self._after_hours_fired.add(tid)
                last = self._after_hours_last
                if last is None or (t - last) >= self.cfg.after_hours_cooldown:
                    self._after_hours_last = t
                    events.append(Event(
                        "after_hours", tid, wall, None, "high",
                        f"Person #{tid} present after hours ({wall:%H:%M})", tr.xyxy))

            # --- fall: box wider than tall, sustained ---
            if self.cfg.fall_enabled and tr.height > 0:
                if tr.width / tr.height >= self.cfg.fall_ratio:
                    t0 = self._lying.setdefault(tid, t)
                    if t - t0 >= self.cfg.fall_seconds:
                        if self._cooldown_ok(("possible_fall", tid, None), t):
                            events.append(Event(
                                "possible_fall", tid, wall, None, "high",
                                f"Person #{tid} appears to be lying on the ground", tr.xyxy))
                else:
                    self._lying.pop(tid, None)

        # tracks that left the frame lose their dwell timers (re-entry restarts the clock)
        for key in [k for k in self._enter if k[0] not in present]:
            self._enter.pop(key, None)
            self._fired_entry.discard(key)
        for tid in [k for k in self._lying if k not in present]:
            self._lying.pop(tid, None)
        self._cleanup(t)
        return events
