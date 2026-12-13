"""Configuration for the intruder detector.

Zones use *normalized* coordinates (0..1) so the same config works at any resolution.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


@dataclass
class Zone:
    name: str
    kind: str  # "restricted" (any entry is an event) or "watch" (only loitering counts)
    polygon: list  # [[x, y], ...] normalized 0..1


@dataclass
class Camera:
    """One CCTV feed. `source` may be an RTSP/HTTP URL, a webcam index, or a video file.

    Put credentials in env vars and reference them: rtsp://user:${CAM1_PASS}@192.168.1.10:554/stream2
    `zones` overrides the global zones for this camera (every camera sees a different scene).
    """
    name: str
    source: object
    zones: Optional[list] = None
    enabled: bool = True
    loop: bool = False      # video-file sources only: replay forever (demo clips)


@dataclass
class Config:
    # --- detection ---
    model: str = "yolov8n.pt"          # yolov8s.pt / yolo11s.pt are better on a T4
    imgsz: int = 640
    conf: float = 0.35
    device: Optional[str] = None       # None = auto (cuda:0 if available)
    tracker: str = "bytetrack.yaml"

    # --- zones & rules ---
    zones: list = field(default_factory=list)
    loiter_seconds: float = 8.0        # dwell time in a watch zone before an alert
    zone_min_seconds: float = 0.5      # must be inside a restricted zone this long (kills flicker)
    after_hours_start: str = "22:00"   # presence anywhere in frame between start..end is an event
    after_hours_end: str = "06:00"
    after_hours_enabled: bool = True
    after_hours_cooldown: float = 300.0  # one after-hours alert per camera per this many seconds (not one per person)
    fall_enabled: bool = True
    fall_ratio: float = 1.2            # bbox w/h above this = lying down
    fall_seconds: float = 1.5
    event_cooldown: float = 20.0       # same (type, track) will not re-fire within this many seconds

    # --- clock for after-hours (useful when replaying a daytime video) ---
    # None = real wall clock. Set e.g. "2026-12-13 23:30:00" to pretend the video started then.
    simulated_start: Optional[str] = None

    # --- faces (optional) ---
    faces_enabled: bool = False
    authorized_dir: str = "authorized_faces"   # authorized_faces/<person_name>/*.jpg
    face_threshold: float = 0.40               # cosine similarity
    face_every_n_frames: int = 10
    unknown_after_attempts: int = 3            # failed identifications before "unknown_person" fires

    # --- AI triage via Groq (optional) ---
    groq_enabled: bool = True
    groq_model: str = field(default_factory=lambda: os.environ.get(
        "GROQ_VISION_MODEL", "qwen/qwen3.8-27b"))
    groq_image_side: int = 768         # longest side of the snapshot sent to Groq (768 ~ 450 tokens; 1024 ~ 800, better detail)
    groq_min_interval: float = 4.0     # seconds between API calls (free tier: ~8000 tokens/min, ~450 per image call)
    suppress_low_threat: bool = True   # if Groq says "low", log it but do not alert ...
    # ... EXCEPT these rule types, which always alert at once (the rule is the policy: nobody should be there).
    # The AI still rates them and its opinion follows as a second message.
    always_alert_types: list = field(default_factory=lambda: ["restricted_zone", "after_hours"])
    groq_max_per_run: int = 40         # cap API calls per run (rest are alerted on rules alone)

    # --- output ---
    out_dir: str = "out"
    save_video: bool = True            # annotated video when processing a FILE
    process_every_n: int = 1           # >1 skips frames for speed (files only; live uses target_fps)

    # --- live CCTV / multi-camera (see Monitor) ---
    cameras: list = field(default_factory=list)
    target_fps: float = 5.0            # live: max frames/sec analysed per camera (people detection needs far less than 25)
    rtsp_tcp: bool = True              # TCP transport: fewer smeared/garbled frames than UDP on Wi-Fi/LAN
    stale_seconds: float = 10.0        # no new frame for this long = camera counts as offline
    reconnect_min: float = 1.0         # reconnect backoff: starts here ...
    reconnect_max: float = 30.0        # ... doubles up to this
    offline_alert_seconds: float = 120.0   # alert once if a camera stays offline this long (0 = off). Covers tampering/power loss
    save_live_video: bool = False      # annotated 24/7 recording; OFF by default so the disk cannot fill up
    retention_days: int = 14           # delete snapshots + non-confirmed events older than this (0 = keep forever)
    groq_max_per_hour: int = 60        # live: rolling cap on Groq calls (free-tier friendly); rule-only alerts beyond it
    alert_min_interval: float = 1.2    # seconds between Telegram sends (Telegram rate-limits a chat to ~1 msg/s)
    health_interval: float = 5.0       # how often camera health is written for the dashboard
    # --- learn-normal anomaly detection (see baseline.py) ---
    anomaly_enabled: bool = True
    learn_hours: float = 24.0          # a new camera learns its normal for this long, then arms itself (0 = do not auto-start)
    baseline_min_seconds: float = 40.0 # person-seconds needed before the model is trusted (an empty camera keeps learning)
    time_model_hours: float = 24.0     # the time-of-day model is only used after this much learning (needs a full day)
    run_speed: float = 2.6             # body-heights/s above which movement counts as running (walking ~1)
    loc_seconds: float = 1.5           # how long somebody must stay in a never-visited spot before it is flagged
    baseline_dir: str = ""             # where the learned models are kept ("" = not saved); demo.py uses data/baselines
    # --- evidence footage + incident reports ---
    record_mode: str = "events"        # events = a clip around every incident | continuous = + 24/7 segments | off
    clip_pre_seconds: float = 8.0      # footage kept from BEFORE the event
    clip_post_seconds: float = 12.0    # ... and after it
    record_fps: float = 10.0           # frames/sec stored in clips (jpeg-compressed ring buffer, then h264)
    recording_days: int = 3            # continuous segments older than this are deleted
    recording_max_gb: float = 5.0      # ... and the oldest go first when the total passes this
    reports_enabled: bool = True       # PDF incident report for every alerted incident

    def sim_start_dt(self) -> Optional[datetime]:
        return datetime.fromisoformat(self.simulated_start) if self.simulated_start else None


DEFAULT_ZONES = [
    Zone("restricted_area", "restricted", [[0.55, 0.30], [0.98, 0.30], [0.98, 0.98], [0.55, 0.98]]),
    Zone("watch_area", "watch", [[0.02, 0.55], [0.45, 0.55], [0.45, 0.98], [0.02, 0.98]]),
]


def load_dotenv(path: Optional[str] = None) -> list:
    """Load KEY=VALUE lines from a .env file into os.environ (no extra dependency).

    Looks in the current folder, then the project root. Variables already set in the real environment
    win, so a shell `set GROQ_API_KEY=...` or a Colab secret overrides the file. Returns the names loaded.
    """
    if os.environ.get("INTRUDER_NO_DOTENV"):      # tests set this so they can never use real keys / send real alerts
        return []
    candidates = [path] if path else [os.path.join(os.getcwd(), ".env"),
                                      os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")]
    loaded = []
    for p in candidates:
        if not p or not os.path.isfile(p):
            continue
        with open(p, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and v and k not in os.environ:
                    os.environ[k] = v
                    loaded.append(k)
        break
    return loaded


def load_config(path: Optional[str] = None, **overrides) -> Config:
    """Load a YAML config (optional) and apply keyword overrides. Also loads .env first."""
    load_dotenv()
    data = {}
    if path and os.path.exists(path):
        if yaml is None:
            raise RuntimeError("pyyaml is required to load a YAML config")
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    data.update(overrides)
    raw_zones = data.pop("zones", None)
    raw_cams = data.pop("cameras", None)
    cfg = Config(**data)
    cfg.zones = list(DEFAULT_ZONES) if raw_zones is None else _parse_zones(raw_zones)
    cfg.cameras = [_parse_camera(c) for c in (raw_cams or [])]
    names = [c.name for c in cfg.cameras]
    if len(set(names)) != len(names):
        raise ValueError(f"camera names must be unique, got {names}")
    return cfg


def _parse_zones(raw) -> list:
    return [z if isinstance(z, Zone) else Zone(**z) for z in raw]


def _parse_camera(c) -> Camera:
    if isinstance(c, Camera):
        return c
    c = dict(c)
    if "name" not in c or "source" not in c:
        raise ValueError(f"each camera needs 'name' and 'source': {c}")
    src = c["source"]
    if isinstance(src, str):
        src = os.path.expandvars(src.strip())      # ${CAM1_PASS} -> env var, keeps passwords out of the yaml
        if src.isdigit():
            src = int(src)
    zones = c.get("zones")
    return Camera(name=str(c["name"]), source=src,
                  zones=None if zones is None else _parse_zones(zones),
                  enabled=bool(c.get("enabled", True)), loop=bool(c.get("loop", False)))


def camera_config(cfg: Config, cam: Camera) -> Config:
    """Per-camera copy of the config (own zones; everything else shared)."""
    from dataclasses import replace
    return replace(cfg, zones=list(cam.zones) if cam.zones is not None else list(cfg.zones))
