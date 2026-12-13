"""End-to-end pipeline: frames -> detect/track -> rules (+faces) -> snapshot -> Groq triage -> alert -> DB.

Triage      shared service: Groq second opinion + Telegram alerts + DB updates, off the video thread
CameraRunner  one camera: tracker + rules + faces; run_file() for clips, run_live() for CCTV streams
Pipeline    single-source convenience wrapper (what the Colab notebook uses)
Monitor (monitor.py) runs many CameraRunners at once
"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta

import cv2
import numpy as np

from .alerts import Alerter
from .config import Config
from .detector import PersonTracker
from .faces import FaceGate
from .groq_ai import GroqTriage
from .baseline import Baseline, baseline_path
from .recorder import Recorder
from .rules import Event, RuleEngine
from .sources import FrameSource, is_live_source, mask_url
from .storage import EventStore

COLORS = {"ok": (80, 200, 80), "alert": (40, 40, 230), "unknown": (0, 140, 255),
          "zone_restricted": (40, 40, 230), "zone_watch": (0, 200, 255)}


def draw_zones(frame, cfg):
    h, w = frame.shape[:2]
    overlay = frame.copy()
    for z in cfg.zones:
        poly = (np.array(z.polygon, dtype=np.float32) * [w, h]).astype(np.int32)
        col = COLORS["zone_restricted"] if z.kind == "restricted" else COLORS["zone_watch"]
        cv2.fillPoly(overlay, [poly], col)
        cv2.polylines(frame, [poly], True, col, 2)
        cv2.putText(frame, z.name, tuple(poly[0] + [6, 20]), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
    cv2.addWeighted(overlay, 0.18, frame, 0.82, 0, frame)
    return frame


def annotate(frame, cfg, tracks, flagged_ids, identities, hud=""):
    out = draw_zones(frame.copy(), cfg)
    for tr in tracks:
        x1, y1, x2, y2 = map(int, tr.xyxy)
        ident = identities.get(tr.track_id)
        if tr.track_id in flagged_ids:
            col = COLORS["alert"]
        elif ident == "unknown":
            col = COLORS["unknown"]
        else:
            col = COLORS["ok"]
        label = f"#{tr.track_id}" + (f" {ident}" if ident else "")
        cv2.rectangle(out, (x1, y1), (x2, y2), col, 2)
        cv2.circle(out, (int((x1 + x2) / 2), y2), 4, col, -1)
        cv2.putText(out, label, (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
    if hud:
        cv2.putText(out, hud, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2)
    return out


class Triage:
    """Shared by all cameras. Never blocks a video loop: events are queued as tiny items (the snapshot is
    already on disk), and workers do Groq triage -> Telegram -> DB.

    Two kinds of event:
      * always-alert types (cfg.always_alert_types: restricted_zone, after_hours by default). The rule itself is the
        policy ("nobody should be here"), so the alert goes out IMMEDIATELY and the AI never suppresses it. The AI
        still looks at the snapshot and its rating + description follow as a second message.
      * everything else (loitering, falls, ...): the AI decides. `low` = logged only, medium/high = alert.
    """

    def __init__(self, cfg: Config, store: EventStore, live: bool = False):
        self.cfg, self.store = cfg, store
        self.ai = GroqTriage(cfg)
        self.alerter = Alerter(cfg.alert_min_interval)
        self._q: queue.Queue = queue.Queue(maxsize=500)        # AI triage
        self._fast_q: queue.Queue = queue.Queue(maxsize=500)   # immediate alerts, never waits for the AI
        # file runs: a fixed budget per run. live: unlimited run budget, but a rolling per-hour cap.
        self._budget = float("inf") if live else (cfg.groq_max_per_run if cfg.groq_max_per_run > 0 else float("inf"))
        self._hourly = deque()
        self.n_alerted = self.n_suppressed = 0
        self._worker = threading.Thread(target=self._loop, name="triage", daemon=True)
        self._fast = threading.Thread(target=self._fast_loop, name="alerts", daemon=True)
        self._worker.start()
        self._fast.start()

    def always_alert(self, ev: Event) -> bool:
        return ev.type in self.cfg.always_alert_types

    def submit(self, ev: Event):
        try:
            if self.always_alert(ev):
                self._fast_q.put_nowait(ev)
            self._q.put_nowait(ev)
        except queue.Full:
            print(f"[triage] queue full, event #{ev.id} stays in the log but may not be alerted")

    def _ai_allowed(self) -> bool:
        if not self.ai.available or self._budget <= 0:
            return False
        if self.cfg.groq_max_per_hour > 0:
            now = time.time()
            while self._hourly and now - self._hourly[0] > 3600:
                self._hourly.popleft()
            if len(self._hourly) >= self.cfg.groq_max_per_hour:
                return False
            self._hourly.append(now)
        self._budget -= 1
        return True

    def _send_alert(self, ev: Event):
        self.alerter.send(ev, ev.snapshot_path)
        ev.alerted = True
        self.n_alerted += 1
        self.store.mark_alerted(ev.id)

    def _fast_loop(self):
        while True:
            ev = self._fast_q.get()
            try:
                if ev is None:
                    return
                self._send_alert(ev)
            except Exception as e:  # noqa: BLE001
                print(f"[alerts] error: {e.__class__.__name__}: {e}")
            finally:
                self._fast_q.task_done()

    def _loop(self):
        while True:
            ev = self._q.get()
            try:
                if ev is None:
                    return
                result = None
                if ev.snapshot_path and self._ai_allowed():
                    image = cv2.imread(ev.snapshot_path)
                    if image is not None:
                        result = self.ai.triage(image, ev)
                if result:
                    ev.ai_threat, ev.ai_description = result["threat_level"], result["description"]
                    self.store.update_ai(ev.id, ev.ai_threat, ev.ai_description)
                if self.always_alert(ev):          # already alerted by the fast path: just add the AI's opinion
                    if result:
                        note = ("Looks like normal activity, but the alert stands: nobody should be here."
                                if result["threat_level"] == "low" else "")
                        self.alerter.notify(f"🤖 AI check on {ev.type.replace('_', ' ')} #{ev.id}"
                                            f"{' (' + ev.camera + ')' if ev.camera else ''}: "
                                            f"{result['threat_level'].upper()}. {result['description']} {note}".strip())
                    continue
                suppress = bool(result and result["threat_level"] == "low" and self.cfg.suppress_low_threat)
                if not suppress:
                    self._send_alert(ev)
                else:
                    self.n_suppressed += 1
                    print(f"[triage] suppressed as low threat: {ev.camera} {ev.type} #{ev.track_id} - {result['description']}")
            except Exception as e:  # noqa: BLE001
                print(f"[triage] error: {e.__class__.__name__}: {e}")
            finally:
                self._q.task_done()

    # ---------- evidence clip finished -> report ----------
    def clip_ready(self, event_ids, clip_path: str, keyframes):
        """Called by a camera's Recorder once the clip around an incident is written."""
        self.store.set_clip(event_ids, clip_path)
        if self.cfg.reports_enabled:
            threading.Thread(target=self._make_report, args=(list(event_ids), clip_path), daemon=True,
                             name="report").start()

    def _make_report(self, event_ids, clip_path):
        try:
            time.sleep(1.5)                      # let the AI verdict / alert flags land in the DB first
            rows = [self.store.get(i) for i in event_ids]
            alerted = [r for r in rows if r and r.get("alerted")]
            if not alerted:
                return                           # AI judged it normal and it was suppressed: clip kept, no report
            from .report import build_report
            path = build_report(self.store, alerted[0]["id"], self.cfg.out_dir, clip_path)
            if not path:
                return
            self.store.set_report(event_ids, path)
            ev = alerted[0]
            cap = (f"Incident report #{ev['id']} - {ev['type'].replace('_', ' ')} on {ev.get('camera') or 'camera'} "
                   f"at {ev['ts'][11:19]}")
            self.alerter.send_file(path, cap, "document")
            self.alerter.send_file(clip_path, f"Evidence clip, incident #{ev['id']}", "video")
        except Exception as e:  # noqa: BLE001
            print(f"[report] failed: {e.__class__.__name__}: {e}")

    def drain(self):
        self._fast_q.join()
        self._q.join()

    def close(self):
        self._fast_q.put(None)
        self._q.put(None)
        self._fast.join(timeout=5)
        self._worker.join(timeout=5)


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name) or "cam"


class CameraRunner:
    """Everything that is per-camera: tracker (ByteTrack ids are per-stream), rules, faces, counters."""

    def __init__(self, cfg: Config, name: str, triage: Triage, store: EventStore, tracker=None):
        self.cfg, self.name, self.triage, self.store = cfg, name, triage, store
        os.makedirs(os.path.join(cfg.out_dir, "snapshots"), exist_ok=True)
        self.tracker = tracker or PersonTracker(cfg)
        self.rules = RuleEngine(cfg)
        self.faces = FaceGate(cfg) if cfg.faces_enabled else None
        self._flagged: dict = {}
        self.n_events = 0
        self.src: FrameSource | None = None
        self.proc_fps = 0.0
        self.last_vis = None          # newest annotated frame (Monitor --show reads it from the main thread)
        self.keep_vis = False
        # for the web demo: newest RAW frame (every frame, so the picture is smooth) + latest detections to draw on it
        self.latest_frame = None
        self.overlay = ([], set(), {})
        self.overlay_t = 0.0              # when `overlay` was computed (monotonic) and the one before it: lets the
        self.overlay_prev, self.overlay_prev_t = [], 0.0   # console slide boxes along their velocity (no visible lag)
        self._jpg_cache: dict = {}
        self.n_people = 0
        self.wall_offset = timedelta(0)   # demo "night mode": pretend the clock is shifted
        self.rec = Recorder(cfg, name, on_clip=triage.clip_ready)
        self.base = Baseline(cfg, name, baseline_path(cfg, name))      # learns this camera's normal; flags what does not fit
        if cfg.anomaly_enabled and cfg.learn_hours > 0 and self.base.state == "off":
            self.base.start_learning(cfg.learn_hours * 60)
        self._paths: dict = {}            # track id -> deque of (t, x_norm, y_norm): the movement trail for the report
        self._t_now = 0.0
        self._frame_wh = (1, 1)

    # ---------- shared per-frame logic ----------
    def reset_state(self):
        """New stream session (reconnect): old track ids and dwell timers are meaningless."""
        self.tracker.reset()
        self.rules = RuleEngine(self.cfg)
        self._flagged.clear()
        self._paths.clear()
        if self.faces is not None:
            self.faces.identity.clear()
            self.faces.attempts.clear()

    def set_zones(self, zones: list):
        """Replace this camera's zones while running (the web demo's zone editor)."""
        self.cfg.zones = list(zones)
        self.rules._polys.clear()
        self.rules._enter.clear()
        self.rules._fired_entry.clear()

    def set_night(self, on: bool):
        """Demo helper: shift the clock to 23:30 so the after-hours rule can be shown in daylight."""
        now = datetime.now()
        self.wall_offset = (now.replace(hour=23, minute=30, second=0, microsecond=0) - now) if on else timedelta(0)
        self.rules._after_hours_last = None
        self.rules._after_hours_fired.clear()

    @property
    def night(self) -> bool:
        return self.wall_offset != timedelta(0)

    def _emit(self, ev: Event, frame, tracks, identities):
        ev.camera = self.name
        snap = annotate(frame, self.cfg, [t for t in tracks if t.track_id == ev.track_id],
                        {ev.track_id}, identities, f"{self.name} | {ev.type} | {ev.ts:%H:%M:%S}")
        fname = f"{ev.ts:%Y%m%d_%H%M%S}_{_safe(self.name)}_{ev.type}_{ev.track_id}.jpg"
        path = os.path.join(self.cfg.out_dir, "snapshots", fname)
        cv2.imwrite(path, snap, [cv2.IMWRITE_JPEG_QUALITY, 90])
        ev.snapshot_path = path
        pth = self._paths.get(ev.track_id)
        if pth:
            ev.meta = {"path": [[round(x, 4), round(y, 4), round(ti - self._t_now, 1)] for ti, x, y in pth],
                       "frame": list(self._frame_wh), "seen_seconds": round(self._t_now - pth[0][0], 1)}
        ev.id = self.store.add(ev)
        self.rec.mark(ev.id)
        self.triage.submit(ev)

    def _step(self, frame, t: float, wall: datetime, idx: int):
        H, W = frame.shape[:2]
        tracks = self.tracker(frame)
        self._t_now, self._frame_wh = t, (W, H)
        for tr in tracks:
            ax, ay = tr.anchor
            self._paths.setdefault(tr.track_id, deque(maxlen=400)).append((t, ax / W, ay / H))
        if len(self._paths) > 40:                                           # forget people not seen for a minute
            self._paths = {k: v for k, v in self._paths.items() if t - v[-1][0] < 60}
        events = self.rules.update(tracks, t, wall, (W, H))
        events += self.base.observe(tracks, t, wall, (W, H), set(self._flagged))
        identities = {}
        if self.faces:
            for tr in self.faces.update(tracks, frame, idx):
                events.append(Event("unknown_person", tr.track_id, wall, None, "high",
                                    f"Unrecognised person #{tr.track_id} (not in authorized list)", tr.xyxy))
            identities = self.faces.identity
        for ev in events:
            self._emit(ev, frame, tracks, identities)
            self._flagged[ev.track_id] = t
        self.n_events += len(events)
        self._flagged = {k: v for k, v in self._flagged.items() if t - v < 3.0}   # bounded: keep last 3s only
        return tracks, events, identities, set(self._flagged)

    # ---------- a video file / clip ----------
    def run_file(self, source, max_frames: int | None = None, video_name: str = "annotated.avi",
                 on_frame=None) -> dict:
        cfg = self.cfg
        src = FrameSource(source, name=self.name, live=False)
        src.start()
        fps, W, H, total = src.fps, src.width, src.height, src.total_frames
        writer = None
        video_path = os.path.join(cfg.out_dir, video_name)
        if cfg.save_video:
            writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"MJPG"),
                                     max(1.0, fps / cfg.process_every_n), (W, H))
        t_start_wall = cfg.sim_start_dt() or datetime.now()
        t0 = time.time()
        counted_before = self.n_events
        idx = n_proc = 0
        self.tracker.reset()
        print(f"[run] {mask_url(source)} {W}x{H} @ {fps:.1f}fps, {total or '?'} frames, device={self.tracker.device}")
        try:
            while True:
                got = src.read()
                if got is None or (max_frames and idx >= max_frames):
                    break
                frame, _ = got
                idx += 1
                if (idx - 1) % cfg.process_every_n:
                    continue
                n_proc += 1
                t = idx / fps
                wall = t_start_wall + timedelta(seconds=t)
                tracks, events, identities, flagged = self._step(frame, t, wall, idx)
                elapsed = max(1e-6, time.time() - t0)
                hud = f"{wall:%H:%M:%S}  people:{len(tracks)}  events:{self.n_events - counted_before}  {n_proc / elapsed:.0f} fps"
                vis = annotate(frame, cfg, tracks, flagged, identities, hud)
                if writer is not None:
                    writer.write(vis)
                if on_frame is not None and on_frame(vis, idx) is False:
                    break
                if idx % 100 == 0:
                    print(f"[run] frame {idx}/{total or '?'}  {n_proc / elapsed:.1f} fps  events={self.n_events - counted_before}")
        except KeyboardInterrupt:
            print("[run] interrupted")
        finally:
            src.stop()
            if writer is not None:
                writer.release()
        elapsed = time.time() - t0
        return {"frames": idx, "processed": n_proc, "seconds": round(elapsed, 1),
                "fps": round(n_proc / max(elapsed, 1e-6), 1), "events": self.n_events - counted_before,
                "video": video_path if cfg.save_video else None}

    # ---------- a live CCTV stream (RTSP / HTTP / webcam) ----------
    def run_live(self, source, stop: threading.Event, on_frame=None, live: bool | None = None) -> dict:
        """Runs until `stop` is set. Survives camera drop-outs (FrameSource reconnects; state is reset)."""
        cfg = self.cfg
        src = self.src = FrameSource(source, name=self.name, live=live, tcp=cfg.rtsp_tcp,
                                     stale_seconds=cfg.stale_seconds, reconnect_min=cfg.reconnect_min,
                                     reconnect_max=cfg.reconnect_max)
        ok = src.start(wait=10.0)
        print(f"[{self.name}] {'connected' if ok else 'not reachable yet, will keep retrying'}: {mask_url(source)}  "
              f"device={self.tracker.device}  analysing <= {cfg.target_fps:g} fps")
        min_dt = 1.0 / cfg.target_fps if cfg.target_fps > 0 else 0.0
        writer = None
        sim0 = cfg.sim_start_dt()
        t0 = last_proc = time.monotonic()
        last_seq = gen = n_proc = 0
        counted_before = self.n_events
        fps_t, fps_n = t0, 0
        try:
            while not stop.is_set():
                got = src.read(last_seq, timeout=1.0)
                if got is None:
                    if src.finished:              # a video file used as a "camera" ran out
                        break
                    continue
                frame, last_seq = got
                self.latest_frame = frame
                self.rec.feed(frame)
                if not src.live:
                    stop.wait(1.0 / src.fps)      # replay a file at real-time speed, like a camera would deliver it
                now = time.monotonic()
                if now - last_proc < min_dt:
                    continue                      # camera is faster than we need: skip, keep newest
                last_proc = now
                if src.generation != gen:
                    if gen:                       # reconnect (not the very first connect)
                        print(f"[{self.name}] stream restored: resetting tracker state")
                        self.reset_state()
                    gen = src.generation
                n_proc += 1
                fps_n += 1
                t = now - t0
                wall = (sim0 + timedelta(seconds=t)) if sim0 else datetime.now() + self.wall_offset
                tracks, events, identities, flagged = self._step(frame, t, wall, n_proc)
                self.overlay_prev, self.overlay_prev_t = self.overlay[0], self.overlay_t
                self.overlay, self.n_people = (tracks, flagged, identities), len(tracks)
                self.overlay_t = time.monotonic()
                if now - fps_t >= 5.0:
                    self.proc_fps, fps_t, fps_n = fps_n / (now - fps_t), now, 0
                if self.keep_vis or cfg.save_live_video or on_frame:
                    hud = f"{self.name}  {wall:%H:%M:%S}  people:{len(tracks)}  {self.proc_fps:.1f} fps"
                    vis = annotate(frame, cfg, tracks, flagged, identities, hud)
                    self.last_vis = vis if self.keep_vis else None
                    if cfg.save_live_video:
                        if writer is None:
                            path = os.path.join(cfg.out_dir, f"{_safe(self.name)}_{datetime.now():%Y%m%d_%H%M%S}.avi")
                            writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), max(1.0, cfg.target_fps),
                                                     (vis.shape[1], vis.shape[0]))
                        writer.write(vis)
                    if on_frame is not None and on_frame(vis, n_proc) is False:
                        break
        finally:
            src.stop()
            self.rec.close()
            self.base.save()
            if writer is not None:
                writer.release()
        return {"processed": n_proc, "events": self.n_events - counted_before, "reconnects": src.reconnects}

    def stats(self) -> dict:
        s = self.src
        if s is None:
            return {"status": "starting", "fps": 0.0, "reconnects": 0, "last_frame_age": float("inf")}
        return {"status": s.status, "fps": self.proc_fps, "reconnects": s.reconnects,
                "last_frame_age": s.seconds_since_frame}


class Pipeline:
    """One source (video file, webcam, or a single CCTV URL), everything wired. Colab uses this."""

    def __init__(self, cfg: Config, name: str = "main"):
        self.cfg = cfg
        os.makedirs(os.path.join(cfg.out_dir, "snapshots"), exist_ok=True)
        self.store = EventStore(cfg.out_dir)
        self.triage = Triage(cfg, self.store, live=False)
        self.runner = CameraRunner(cfg, name, self.triage, self.store)
        self.tracker = self.runner.tracker

    def run(self, source, max_frames: int | None = None, video_name: str = "annotated.avi",
            on_frame=None) -> dict:
        if is_live_source(source):
            stop = threading.Event()
            print("[run] live source: Ctrl+C to stop")
            try:
                res = self.runner.run_live(source, stop, on_frame=on_frame)
            except KeyboardInterrupt:
                stop.set()
                res = {}
            summary = {**res, "db": self.store.path}
        else:
            summary = self.runner.run_file(source, max_frames, video_name, on_frame)
            print("[run] waiting for AI triage / alerts to finish ...")
            self.triage.drain()
            summary.update({"alerted": self.triage.n_alerted, "suppressed_by_ai": self.triage.n_suppressed,
                            "db": self.store.path})
        print("[run] done:", summary)
        return summary

    def close(self):
        self.triage.close()
        self.store.close()
