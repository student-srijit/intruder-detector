"""Multi-camera supervisor: the always-on service you point at your CCTV system.

    Monitor(cfg).run()      # cfg.cameras = [Camera(name, rtsp_url, zones?), ...]

* one thread + one tracker per camera (track ids are per-stream), ONE shared Groq/Telegram/DB service
* a camera that crashes or drops is restarted on its own; the others keep running
* writes camera health to the DB (dashboard shows online/offline) and sends a Telegram notice when a
  camera stays offline too long (power cut, cable pulled, camera covered/tampered) and when it returns
* housekeeping: deletes old snapshots/events so the disk cannot fill up
* cameras can be added / removed while running (used by the web demo)
"""
from __future__ import annotations

import os
import threading
import time
import traceback

from .config import Camera, Config, camera_config
from .pipeline import CameraRunner, Triage
from .sources import mask_url
from .storage import EventStore


def _check_source(cam: Camera):
    if isinstance(cam.source, str) and "${" in cam.source:
        raise ValueError(f"camera '{cam.name}': environment variable in its source is not set: {mask_url(cam.source)}")


class Monitor:
    def __init__(self, cfg: Config, show: bool = False, tracker_factory=None, allow_empty: bool = False):
        self.cfg = cfg
        self.show = show
        self.tracker_factory = tracker_factory
        self.cams = [c for c in cfg.cameras if c.enabled]
        if not self.cams and not allow_empty:
            raise ValueError("no enabled cameras: add a `cameras:` list to config.yaml (see README) or pass --source")
        for c in self.cams:
            _check_source(c)
        os.makedirs(os.path.join(cfg.out_dir, "snapshots"), exist_ok=True)
        self.stop = threading.Event()
        self.store = EventStore(cfg.out_dir)
        self.triage = Triage(cfg, self.store, live=True)
        self.runners: dict = {}
        self._stops: dict = {}
        self._threads: dict = {}
        self._lock = threading.RLock()
        self._offline_since: dict = {}
        self._offline_alerted: set = set()
        for c in self.cams:
            self._make_runner(c)

    # ---------- camera management ----------
    def _make_runner(self, cam: Camera) -> CameraRunner:
        ccfg = camera_config(self.cfg, cam)
        tracker = self.tracker_factory(ccfg) if self.tracker_factory else None
        r = CameraRunner(ccfg, cam.name, self.triage, self.store, tracker=tracker)
        r.keep_vis = self.show
        self.runners[cam.name] = r
        return r

    def _start_thread(self, cam: Camera):
        self._stops[cam.name] = threading.Event()
        th = threading.Thread(target=self._supervise, args=(cam,), name=f"cam-{cam.name}", daemon=True)
        self._threads[cam.name] = th
        th.start()

    def add_camera(self, cam: Camera, start: bool = True) -> CameraRunner:
        """Add a camera while running (load the model, start its thread)."""
        _check_source(cam)
        with self._lock:
            if cam.name in self.runners:
                raise ValueError(f"camera '{cam.name}' already exists")
            self.cams.append(cam)
            r = self._make_runner(cam)
            if start:
                self._start_thread(cam)
            return r

    def remove_camera(self, name: str):
        with self._lock:
            ev, th = self._stops.get(name), self._threads.get(name)
            if ev is not None:
                ev.set()
            self.cams = [c for c in self.cams if c.name != name]
        if th is not None:
            th.join(timeout=6)
        with self._lock:
            self.runners.pop(name, None)
            self._stops.pop(name, None)
            self._threads.pop(name, None)
            self._offline_since.pop(name, None)
            self._offline_alerted.discard(name)
        self.store.delete_camera(name)

    # ---------- per-camera thread ----------
    def _supervise(self, cam: Camera):
        runner, stop = self.runners[cam.name], self._stops[cam.name]
        while not stop.is_set() and not self.stop.is_set():
            try:
                runner.run_live(cam.source, _either(stop, self.stop))
                if stop.is_set() or self.stop.is_set():
                    return
                if cam.loop:                      # a demo clip reached its end: play it again
                    runner.reset_state()
                    continue
                print(f"[{cam.name}] source finished")
                return
            except Exception as e:  # noqa: BLE001
                print(f"[{cam.name}] crashed: {e.__class__.__name__}: {e}\n{traceback.format_exc()}")
                if stop.wait(5):
                    return
                runner.reset_state()
                print(f"[{cam.name}] restarting")

    # ---------- health / housekeeping ----------
    def _health(self):
        now = time.monotonic()
        with self._lock:
            cams = list(self.cams)
        for c in cams:
            r = self.runners.get(c.name)
            if r is None:
                continue
            st = r.stats()
            self.store.upsert_camera(c.name, mask_url(c.source), st["status"], st["fps"],
                                     st["reconnects"], st["last_frame_age"])
            if st["status"] == "offline":
                since = self._offline_since.setdefault(c.name, now)
                limit = self.cfg.offline_alert_seconds
                if limit > 0 and now - since >= limit and c.name not in self._offline_alerted:
                    self._offline_alerted.add(c.name)
                    secs = now - since
                    dur = f"{secs:.0f} s" if secs < 120 else f"{secs / 60:.0f} min"
                    self.triage.alerter.notify(f"📵 Camera '{c.name}' has been OFFLINE for {dur} "
                                               f"(power / network / tampering?)")
            elif st["status"] == "online":
                if c.name in self._offline_alerted:
                    self._offline_alerted.discard(c.name)
                    self.triage.alerter.notify(f"✅ Camera '{c.name}' is back online")
                self._offline_since.pop(c.name, None)

    def _housekeep(self):
        removed = 0
        for path in self.store.purge_older_than(self.cfg.retention_days):
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
        if removed:
            print(f"[housekeeping] removed {removed} files (snapshots/clips/reports) older than {self.cfg.retention_days} days")
        from .recorder import prune_recordings
        n = prune_recordings(self.cfg.out_dir, self.cfg.recording_days, self.cfg.recording_max_gb)
        if n:
            print(f"[housekeeping] removed {n} old continuous recording segments")

    # ---------- main ----------
    def run(self, keep_alive: bool = False):
        """Blocks. Ends on Ctrl+C, stop.set(), or (unless keep_alive) when every source has finished."""
        names = ", ".join(c.name for c in self.cams) or "(none yet)"
        print(f"[monitor] starting {len(self.cams)} camera(s): {names}.  Ctrl+C to stop")
        for c in list(self.cams):
            if c.name not in self._threads:
                self._start_thread(c)
        next_health = next_house = 0.0
        try:
            while not self.stop.is_set() and (keep_alive or any(t.is_alive() for t in list(self._threads.values()))):
                now = time.monotonic()
                if now >= next_health:
                    self._health()
                    next_health = now + self.cfg.health_interval
                if now >= next_house:
                    self._housekeep()
                    next_house = now + 3600
                if self.show:
                    if self._show_windows():
                        break
                else:
                    self.stop.wait(0.5)
        except KeyboardInterrupt:
            print("\n[monitor] stopping ...")
        finally:
            self.shutdown()

    def _show_windows(self) -> bool:
        """imshow must run on the main thread on Windows/macOS. Returns True when the user pressed q."""
        import cv2
        for name, r in list(self.runners.items()):
            vis = r.last_vis
            if vis is not None:
                cv2.imshow(name, vis)
        return (cv2.waitKey(30) & 0xFF) == ord("q")

    def shutdown(self):
        self.stop.set()
        for ev in list(self._stops.values()):
            ev.set()
        for t in list(self._threads.values()):
            t.join(timeout=5)
        try:
            self._health()
        except Exception:  # noqa: BLE001
            pass
        self.triage.drain()
        self.triage.close()
        self.store.close()
        if self.show:
            import cv2
            cv2.destroyAllWindows()
        print("[monitor] stopped")


class _either:
    """An object with .is_set()/.wait() that is 'set' when either of two Events is set (per-camera stop OR global stop)."""

    def __init__(self, a: threading.Event, b: threading.Event):
        self.a, self.b = a, b

    def is_set(self) -> bool:
        return self.a.is_set() or self.b.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            left = 0.1 if end is None else min(0.1, end - time.monotonic())
            if left <= 0:
                break
            self.a.wait(left)
        return self.is_set()
