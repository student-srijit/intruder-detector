"""Evidence footage.

* events mode (default): every camera keeps a small ring buffer of the last seconds (jpeg-compressed, so ~2 MB).
  When something is flagged, the clip runs from `clip_pre_seconds` BEFORE the event to `clip_post_seconds` after it
  (overlapping events extend the same clip) and is encoded to a browser-playable mp4.
* continuous mode: additionally records 24/7 into 5-minute mp4 segments, deleted after `recording_days` / above
  `recording_max_gb`, so the disk cannot fill up.
Needs ffmpeg (on PATH, or the `imageio-ffmpeg` pip package, which bundles one). Without it, recording is off and says so.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime

import cv2

MAX_CLIP_SECONDS = 90.0


def find_ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def safe(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name) or "cam"


def encode_mp4(jpegs: list, fps: float, out_path: str, ffmpeg: str) -> bool:
    """jpeg frames (bytes) -> h264 mp4 through ffmpeg's stdin."""
    if not jpegs:
        return False
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", f"{max(1.0, fps):.2f}", "-c:v", "mjpeg",
           "-i", "-", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path]
    try:
        p = subprocess.run(cmd, input=b"".join(jpegs), capture_output=True, timeout=180)
        return p.returncode == 0 and os.path.isfile(out_path) and os.path.getsize(out_path) > 0
    except Exception as e:  # noqa: BLE001
        print(f"[record] ffmpeg failed: {e.__class__.__name__}")
        return False


class Recorder:
    """Per camera. feed() is called for every raw frame by the camera thread; mark() when an event fires."""

    def __init__(self, cfg, name: str, on_clip=None):
        self.cfg, self.name, self.on_clip = cfg, name, on_clip
        self.mode = cfg.record_mode if cfg.record_mode in ("events", "continuous", "off") else "events"
        self.ffmpeg = find_ffmpeg()
        if self.ffmpeg is None and self.mode != "off":
            print(f"[record] {name}: ffmpeg not found, footage recording is off (pip install imageio-ffmpeg)")
        self.clip_dir = os.path.join(cfg.out_dir, "clips")
        self.rec_dir = os.path.join(cfg.out_dir, "recordings", safe(name))
        self._buf: deque = deque()          # (monotonic t, jpeg bytes)
        self._lock = threading.Lock()
        self._last_t = 0.0
        self._pending: dict | None = None   # {start, end, ids, timer, first_wall}
        self._cont = None                   # running ffmpeg for continuous mode
        self._cont_err = False

    # ---------- control ----------
    def set_mode(self, mode: str):
        if mode not in ("events", "continuous", "off"):
            raise ValueError("mode must be events, continuous or off")
        self.mode = mode
        if mode != "continuous":
            self._stop_continuous()

    @property
    def usable(self) -> bool:
        return self.ffmpeg is not None and self.mode != "off"

    # ---------- per frame ----------
    def feed(self, frame, wall: datetime | None = None):
        if not self.usable:
            return
        now = time.monotonic()
        if now - self._last_t < 1.0 / max(1.0, self.cfg.record_fps):
            return
        self._last_t = now
        h, w = frame.shape[:2]
        s = 854.0 / max(h, w)
        img = cv2.resize(frame, (int(w * s), int(h * s))) if s < 1 else frame.copy()
        label = f"{self.name}  {(wall or datetime.now()):%Y-%m-%d %H:%M:%S}"
        cv2.rectangle(img, (0, 0), (8 + 9 * len(label), 20), (0, 0, 0), -1)
        cv2.putText(img, label, (5, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if not ok:
            return
        jpg = buf.tobytes()
        with self._lock:
            self._buf.append((now, jpg))
            keep_from = (self._pending["start"] - 1.0) if self._pending else now - self.cfg.clip_pre_seconds - 1.0
            while self._buf and self._buf[0][0] < keep_from:
                self._buf.popleft()
        if self.mode == "continuous":
            self._write_continuous(jpg)

    # ---------- incident clips ----------
    def mark(self, event_id: int):
        """An event fired now: make sure the clip around it is (or will be) written."""
        if not self.usable or not event_id:
            return
        now = time.monotonic()
        with self._lock:
            p = self._pending
            if p is None:
                p = self._pending = {"start": now - self.cfg.clip_pre_seconds, "ids": [], "timer": None,
                                     "first_wall": datetime.now()}
            p["ids"].append(event_id)
            p["end"] = min(now + self.cfg.clip_post_seconds, p["start"] + MAX_CLIP_SECONDS)
            if p["timer"] is not None:
                p["timer"].cancel()
            delay = max(0.5, p["end"] - now)
            p["timer"] = threading.Timer(delay, self._finalize)
            p["timer"].daemon = True
            p["timer"].start()

    def _finalize(self):
        with self._lock:
            p, self._pending = self._pending, None
            if p is None:
                return
            frames = [(t, j) for t, j in self._buf if p["start"] <= t <= p["end"] + 0.2]
        if len(frames) < 2:
            return
        os.makedirs(self.clip_dir, exist_ok=True)
        stamp = p["first_wall"]
        base = f"{stamp:%Y%m%d_%H%M%S}_{safe(self.name)}_{p['ids'][0]}"
        path = os.path.join(self.clip_dir, base + ".mp4")
        span = max(0.5, frames[-1][0] - frames[0][0])
        if not encode_mp4([j for _, j in frames], len(frames) / span, path, self.ffmpeg):
            print(f"[record] {self.name}: could not write the clip")
            return
        keys = []
        for k, idx in enumerate(sorted({0, len(frames) // 3, 2 * len(frames) // 3, len(frames) - 1})):
            kp = os.path.join(self.clip_dir, f"{base}_k{k}.jpg")
            with open(kp, "wb") as f:
                f.write(frames[idx][1])
            keys.append(kp)
        print(f"[record] {self.name}: clip saved {os.path.basename(path)} ({len(frames)} frames, {span:.0f}s)")
        if self.on_clip:
            try:
                self.on_clip(p["ids"], path, keys)
            except Exception as e:  # noqa: BLE001
                print(f"[record] clip callback failed: {e.__class__.__name__}: {e}")

    # ---------- continuous recording ----------
    def _write_continuous(self, jpg: bytes):
        if self._cont_err:
            return
        if self._cont is None or self._cont.poll() is not None:
            os.makedirs(self.rec_dir, exist_ok=True)
            fps = max(1.0, self.cfg.record_fps)
            cmd = [self.ffmpeg, "-y", "-loglevel", "error", "-use_wallclock_as_timestamps", "1", "-f", "image2pipe",
                   "-c:v", "mjpeg", "-i", "-", "-vf", f"fps={fps:g},scale=trunc(iw/2)*2:trunc(ih/2)*2",
                   "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-pix_fmt", "yuv420p",
                   "-g", str(int(fps * 5)), "-force_key_frames", "expr:gte(t,n_forced*300)",
                   "-f", "segment", "-segment_time", "300", "-reset_timestamps", "1", "-strftime", "1",
                   "-segment_format", "mp4", "-segment_format_options", "movflags=frag_keyframe+empty_moov",
                   os.path.join(self.rec_dir, "%Y%m%d_%H%M%S.mp4")]
            try:
                self._cont = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except Exception as e:  # noqa: BLE001
                print(f"[record] {self.name}: continuous recording failed to start ({e.__class__.__name__})")
                self._cont_err = True
                return
        try:
            self._cont.stdin.write(jpg)
            self._cont.stdin.flush()
        except (BrokenPipeError, OSError):
            self._cont = None

    def _stop_continuous(self):
        c, self._cont = self._cont, None
        if c is not None:
            try:
                c.stdin.close()
                c.wait(timeout=10)
            except Exception:  # noqa: BLE001
                c.kill()

    def close(self):
        with self._lock:
            p = self._pending
        if p is not None and p["timer"] is not None:
            p["timer"].cancel()
            self._finalize()           # do not lose the clip of an incident that is still being recorded
        self._stop_continuous()

    # ---------- listing ----------
    def segments(self) -> list:
        if not os.path.isdir(self.rec_dir):
            return []
        out = []
        for f in sorted(os.listdir(self.rec_dir), reverse=True):
            if f.endswith(".mp4"):
                fp = os.path.join(self.rec_dir, f)
                out.append({"file": f, "mb": round(os.path.getsize(fp) / 1e6, 1),
                            "start": f[:15], "live": self._cont is not None and f == max(os.listdir(self.rec_dir))})
        return out


def prune_recordings(out_dir: str, days: int, max_gb: float) -> int:
    """Delete continuous segments older than `days`, then the oldest ones while the total is above max_gb."""
    root = os.path.join(out_dir, "recordings")
    if not os.path.isdir(root):
        return 0
    files = []
    for d, _, names in os.walk(root):
        files += [os.path.join(d, n) for n in names if n.endswith(".mp4")]
    files.sort(key=os.path.getmtime)
    removed = 0
    cutoff = time.time() - days * 86400 if days > 0 else 0
    total = sum(os.path.getsize(f) for f in files)
    for f in list(files):
        too_old = days > 0 and os.path.getmtime(f) < cutoff
        too_big = max_gb > 0 and total > max_gb * 1e9
        if not (too_old or too_big) or time.time() - os.path.getmtime(f) < 600:   # never touch the segment being written
            continue
        try:
            total -= os.path.getsize(f)
            os.remove(f)
            removed += 1
        except OSError:
            pass
    return removed
