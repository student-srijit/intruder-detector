"""Frame sources: video files, webcams and real CCTV streams (RTSP / HTTP-MJPEG) behind one interface.

Live sources run a background grabber thread that ALWAYS keeps only the newest frame. This matters:
if the detector is slower than the camera (it always is: 25 fps camera vs ~5-15 fps inference) a naive
cap.read() loop falls further and further behind and you end up alerting on what happened a minute ago.

The grabber also survives the things real cameras do: dropped Wi-Fi, a rebooting NVR, a half-dead TCP
session (no frames but no error). It reconnects with exponential backoff and bumps `generation` so the
caller can reset tracker state (old track ids are meaningless after a gap).
"""
from __future__ import annotations

import os
import re
import threading
import time

import cv2

# Must be set before the first VideoCapture is created. TCP avoids the grey/smeared frames UDP gives on lossy links.
# (Users can override by exporting OPENCV_FFMPEG_CAPTURE_OPTIONS themselves.)
_RTSP_TCP_OPTS = "rtsp_transport;tcp"

_LIVE_RE = re.compile(r"^(rtsp|rtsps|rtmp|http|https|udp|tcp|push)://", re.I)


def is_live_source(src) -> bool:
    """webcam index or network stream -> live; anything else is treated as a video file."""
    if isinstance(src, int):
        return True
    return bool(_LIVE_RE.match(str(src).strip()))


def mask_url(src) -> str:
    """rtsp://user:pass@host/x -> rtsp://***@host/x  (never log camera credentials)."""
    return re.sub(r"://[^/]*@", "://***@", str(src))


class PushFeed:
    """Frames PUSHED to us (the phone app POSTs JPEGs to the demo server) instead of pulled from a URL."""

    def __init__(self):
        self.frame = None
        self.seq = 0
        self.cond = threading.Condition()

    def put(self, frame):
        with self.cond:
            self.frame = frame
            self.seq += 1
            self.cond.notify_all()


PUSH_FEEDS: dict = {}
_PUSH_LOCK = threading.Lock()


def get_feed(name: str) -> PushFeed:
    with _PUSH_LOCK:
        return PUSH_FEEDS.setdefault(name, PushFeed())


class PushCapture:
    """Looks like cv2.VideoCapture to FrameSource, so a phone behaves like any other camera."""

    def __init__(self, feed: PushFeed):
        self.feed, self._seq = feed, 0

    def isOpened(self):
        return True

    def read(self):
        with self.feed.cond:
            self.feed.cond.wait_for(lambda: self.feed.seq != self._seq, 2.0)
            if self.feed.seq == self._seq:
                return False, None
            self._seq = self.feed.seq
            return True, self.feed.frame

    def get(self, _prop):
        return 0

    def set(self, *_a):
        return False

    def release(self):
        pass


def _open_capture(src, tcp: bool, timeout_ms: int):
    if isinstance(src, str) and src.lower().startswith("push://"):
        return PushCapture(get_feed(src[7:]))
    if tcp and isinstance(src, str) and src.lower().startswith("rtsp"):
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", _RTSP_TCP_OPTS)
    cap = None
    if isinstance(src, str) and _LIVE_RE.match(src):
        try:  # open/read timeouts so a dead camera cannot hang us forever (OpenCV >= 4.5.2 / 4.6)
            cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
                                                         cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms])
        except (TypeError, cv2.error):
            cap = None
    if cap is None:
        cap = cv2.VideoCapture(src)
    if cap.isOpened():
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:  # noqa: BLE001
            pass
        return cap
    cap.release()
    return None


class FrameSource:
    """read(last_seq) -> (frame, seq) | None.

    * live  : never ends; returns None when no NEW frame arrived within `timeout`.
    * file  : returns every frame in order; `finished` becomes True at EOF.
    `live` may be forced (tests / replaying a file as if it were a camera: EOF then acts like a dropped stream).
    """

    def __init__(self, source, name: str = "cam", live: bool | None = None, tcp: bool = True,
                 stale_seconds: float = 10.0, reconnect_min: float = 1.0, reconnect_max: float = 30.0,
                 open_timeout: float = 8.0):
        self.source = source
        self.name = name
        self.live = is_live_source(source) if live is None else live
        self.tcp = tcp
        self.stale_seconds = stale_seconds
        self.reconnect_min, self.reconnect_max = reconnect_min, reconnect_max
        self.open_timeout_ms = int(open_timeout * 1000)

        self.width = self.height = 0
        self.fps = 0.0
        self.total_frames = 0
        self.finished = False
        self.reconnects = 0
        self.generation = 0          # +1 after every (re)connect; caller resets tracker state when it changes
        self.last_error = ""

        self._cap = None
        self._frame = None
        self._seq = 0
        self._last_frame_at = 0.0    # time.monotonic() of newest frame
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._connected = False

    # ---------- lifecycle ----------
    def start(self, wait: float = 10.0) -> bool:
        """File: opens it (raises if it cannot). Live: starts the grabber and waits up to `wait`s for a first
        frame; returns False if the camera is not up yet (the grabber keeps retrying in the background)."""
        if not self.live:
            self._cap = _open_capture(self.source, False, self.open_timeout_ms)
            if self._cap is None:
                raise RuntimeError(f"cannot open video source: {mask_url(self.source)!r}")
            self._read_props(self._cap)
            self._connected = True
            return True
        self._thread = threading.Thread(target=self._grab_loop, name=f"grab-{self.name}", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + wait
        with self._cond:
            while self._seq == 0 and time.monotonic() < deadline and not self._stop.is_set():
                self._cond.wait(0.2)
        return self._seq > 0

    def stop(self):
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=3)
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:  # noqa: BLE001
                pass
            self._cap = None

    # ---------- reading ----------
    def read(self, last_seq: int = 0, timeout: float = 1.0):
        if not self.live:
            ok, frame = self._cap.read()
            if not ok or frame is None:
                self.finished = True
                return None
            self._seq += 1
            return frame, self._seq
        with self._cond:
            self._cond.wait_for(lambda: self._seq != last_seq or self._stop.is_set(), timeout)
            if self._seq == last_seq or self._frame is None:
                return None
            return self._frame, self._seq

    @property
    def status(self) -> str:
        if not self.live:
            return "done" if self.finished else "online"
        if self._connected and (time.monotonic() - self._last_frame_at) <= self.stale_seconds:
            return "online"
        return "offline"

    @property
    def seconds_since_frame(self) -> float:
        return (time.monotonic() - self._last_frame_at) if self._last_frame_at else float("inf")

    # ---------- internals ----------
    def _read_props(self, cap):
        self.fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        if not (1.0 <= self.fps <= 120.0):   # cameras often report 0 / 90000 for RTSP
            self.fps = 25.0 if self.live else 30.0
        self.width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        self.total_frames = int(n) if (n and n > 0 and not self.live) else 0

    def _grab_loop(self):
        backoff = self.reconnect_min
        while not self._stop.is_set():
            cap = _open_capture(self.source, self.tcp, self.open_timeout_ms)
            if cap is None:
                self.last_error = "open failed"
                self._connected = False
                print(f"[{self.name}] cannot open {mask_url(self.source)}; retry in {backoff:.0f}s")
                if self._stop.wait(backoff):
                    return
                backoff = min(backoff * 2, self.reconnect_max)
                continue
            self._read_props(cap)
            fails, got_any = 0, False
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    fails += 1
                    if fails >= 3:
                        break
                    time.sleep(0.05)
                    continue
                fails = 0
                if not got_any:
                    got_any = True
                    backoff = self.reconnect_min     # healthy again -> reset backoff
                    with self._cond:
                        self.generation += 1
                        self._connected = True
                    print(f"[{self.name}] online {frame.shape[1]}x{frame.shape[0]} @ ~{self.fps:.0f}fps")
                    self.width, self.height = frame.shape[1], frame.shape[0]
                with self._cond:
                    self._frame = frame
                    self._seq += 1
                    self._last_frame_at = time.monotonic()
                    self._cond.notify_all()
            cap.release()
            if self._stop.is_set():
                return
            self._connected = False
            self.reconnects += 1
            self.last_error = "stream lost"
            print(f"[{self.name}] stream lost; reconnecting in {backoff:.0f}s (reconnects={self.reconnects})")
            if self._stop.wait(backoff):
                return
            backoff = min(backoff * 2, self.reconnect_max)
