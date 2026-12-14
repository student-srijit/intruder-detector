"""Tests for the CCTV layer: stream reader, reconnects, multi-camera monitor, storage.
No GPU, model or camera needed (a tiny generated video plays the part of a camera).   Run:  python tests/test_live.py
"""
import os
import sqlite3
import sys
import tempfile
import time

import cv2
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["INTRUDER_NO_DOTENV"] = "1"       # never read the real .env in tests
for k in ("GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ.pop(k, None)      # tests must never call out to Groq / Telegram

from intruder.config import Camera, Zone, camera_config, load_config  # noqa: E402
from intruder.detector import Track  # noqa: E402
from intruder.monitor import Monitor  # noqa: E402
from intruder.sources import FrameSource, is_live_source, mask_url  # noqa: E402
from intruder.storage import EventStore  # noqa: E402

TMP = tempfile.mkdtemp(prefix="intruder_test_")


def make_video(name, frames=30, fps=15, w=320, h=240):
    path = os.path.join(TMP, name)
    vw = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for i in range(frames):
        img = np.zeros((h, w, 3), np.uint8)
        cv2.rectangle(img, (i * 5 % w, 60), (i * 5 % w + 40, 200), (200, 200, 200), -1)
        vw.write(img)
    vw.release()
    return path


def test_source_detection_and_masking():
    assert is_live_source("rtsp://u:p@10.0.0.5:554/s") and is_live_source(0) and is_live_source("HTTP://cam/video")
    assert not is_live_source("clip.mp4") and not is_live_source(r"C:\videos\a.avi")
    m = mask_url("rtsp://admin:s3cret@192.168.1.10:554/stream1")
    assert "s3cret" not in m and "admin" not in m and "192.168.1.10" in m
    assert "s3cret" not in mask_url("rtsp://admin:p@ss@192.168.1.10/x")     # '@' inside a password


def test_config_cameras_env_and_zones():
    os.environ["CAM_TEST_PASS"] = "hunter2"
    zone = {"name": "door", "kind": "restricted", "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}
    cfg = load_config(None, cameras=[
        {"name": "gate", "source": "rtsp://admin:${CAM_TEST_PASS}@10.0.0.9/s1", "zones": [zone]},
        {"name": "usb", "source": "0"},
        {"name": "off", "source": "rtsp://x/y", "enabled": False},
    ])
    gate, usb, off = cfg.cameras
    assert gate.source == "rtsp://admin:hunter2@10.0.0.9/s1"
    assert usb.source == 0 and off.enabled is False
    assert [z.name for z in camera_config(cfg, gate).zones] == ["door"]          # own zones
    assert [z.name for z in camera_config(cfg, usb).zones] == ["restricted_area", "watch_area"]   # falls back to global
    try:
        load_config(None, cameras=[{"name": "a", "source": 0}, {"name": "a", "source": 1}])
        raise AssertionError("duplicate names should fail")
    except ValueError:
        pass


def test_file_source_reads_every_frame():
    src = FrameSource(make_video("f.avi", frames=12))
    src.start()
    n = 0
    while src.read() is not None:
        n += 1
    assert n == 12 and src.finished and src.status == "done"
    src.stop()


def test_live_source_reconnects_and_bumps_generation():
    # replaying a file as a "live" camera: EOF behaves like a dropped stream -> must reconnect by itself
    src = FrameSource(make_video("l.avi", frames=10), live=True, reconnect_min=0.1, reconnect_max=0.2)
    assert src.start(wait=5)
    seen, last, t_end = 0, 0, time.time() + 6
    while time.time() < t_end and src.generation < 2:
        got = src.read(last, timeout=0.5)
        if got:
            _, last = got
            seen += 1
    assert src.generation >= 2 and src.reconnects >= 1, (src.generation, src.reconnects)
    assert seen > 0
    src.stop()


def test_live_source_keeps_only_newest_frame():
    src = FrameSource(make_video("n.avi", frames=60, fps=30), live=True, reconnect_min=0.1)
    assert src.start(wait=5)
    time.sleep(0.5)                       # slow consumer: the grabber keeps going without us
    f1 = src.read(0, timeout=1)
    time.sleep(0.5)
    f2 = src.read(f1[1], timeout=1)
    assert f2 is not None and f2[1] - f1[1] > 1, "consumer should skip stale frames, not queue them"
    src.stop()


def test_dead_camera_stays_offline_without_crashing():
    src = FrameSource("rtsp://127.0.0.1:1/nothing", reconnect_min=0.1, reconnect_max=0.2, open_timeout=1)
    assert src.start(wait=1) is False
    assert src.status == "offline" and src.read(0, timeout=0.1) is None
    src.stop()


def test_store_migrates_old_db_and_purges():
    d = os.path.join(TMP, "old")
    os.makedirs(d)
    c = sqlite3.connect(os.path.join(d, "events.db"))
    c.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, type TEXT NOT NULL, "
              "track_id INTEGER, zone TEXT, severity TEXT, details TEXT, snapshot TEXT, ai_threat TEXT, "
              "ai_description TEXT, alerted INTEGER DEFAULT 0, review TEXT DEFAULT 'pending')")
    c.execute("INSERT INTO events (ts,type,snapshot) VALUES ('2020-01-01T00:00:00','old','a.jpg')")
    c.execute("INSERT INTO events (ts,type,snapshot,review) VALUES ('2020-01-01T00:00:00','kept','b.jpg','real')")
    c.commit()
    c.close()
    st = EventStore(d)                                  # must add the camera column, not crash
    assert "camera" in st.all()[0]
    assert st.purge_older_than(14) == ["a.jpg"]         # old + unreviewed goes; confirmed-real stays
    assert [e["type"] for e in st.all()] == ["kept"]
    st.upsert_camera("gate", "rtsp://***@x/y", "online", 4.9, 0, 0.2)
    st.upsert_camera("gate", "rtsp://***@x/y", "offline", 0, 1, float("inf"))
    st.close()


class WalkerInRestrictedZone:
    """Stand-in for YOLO: one person standing inside the bottom-right restricted zone."""
    device = "cpu"

    def reset(self):
        pass

    def __call__(self, frame):
        h, w = frame.shape[:2]
        return [Track(1, (w * 0.7, h * 0.4, w * 0.8, h * 0.9), 0.9)]


def test_monitor_two_cameras_end_to_end():
    out = os.path.join(TMP, "mon")
    zone_a = Zone("vault", "restricted", [[0.5, 0.3], [1, 0.3], [1, 1], [0.5, 1]])
    cfg = load_config(None, out_dir=out, after_hours_enabled=False, fall_enabled=False, target_fps=20,
                      health_interval=0.2, zone_min_seconds=0.2,
                      zones=[zone_a],
                      cameras=[{"name": "lobby", "source": make_video("c1.avi", frames=45)},
                               {"name": "dock", "source": make_video("c2.avi", frames=45),
                                "zones": [{"name": "gate", "kind": "restricted",
                                           "polygon": [[0.5, 0.3], [1, 0.3], [1, 1], [0.5, 1]]}]}])
    Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone()).run()     # ends when both files finish
    db = sqlite3.connect(os.path.join(out, "events.db"))
    rows = db.execute("SELECT camera, type, zone, alerted, snapshot FROM events ORDER BY camera").fetchall()
    assert [r[0] for r in rows] == ["dock", "lobby"], rows                    # one event per camera, tagged
    assert {r[2] for r in rows} == {"gate", "vault"}                           # each used its OWN zones
    assert all(r[3] == 1 for r in rows)                                        # no Groq key -> rule alert goes out
    assert all(os.path.exists(r[4]) and r[0] in os.path.basename(r[4]) for r in rows)   # snapshot saved, named per camera
    cams = {r[0] for r in db.execute("SELECT name FROM cameras")}
    assert cams == {"lobby", "dock"}                                           # health rows for the dashboard


def test_monitor_rejects_unset_env_var():
    cfg = load_config(None, out_dir=os.path.join(TMP, "x"),
                      cameras=[{"name": "a", "source": "rtsp://u:${DEFINITELY_NOT_SET_123}@h/s"}])
    try:
        Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone())
        raise AssertionError("should have failed")
    except ValueError as e:
        assert "environment variable" in str(e)


def test_web_console_api_and_readonly_protection():
    import json
    import urllib.error
    import urllib.request
    from intruder import webapp
    from intruder.webapp import DemoApp, serve

    clips = os.path.join(TMP, "clips")
    os.makedirs(clips)
    make_video("x.avi", frames=300, fps=30)
    os.replace(os.path.join(TMP, "x.avi"), os.path.join(clips, "walker.avi"))
    cfg = load_config(None, out_dir=os.path.join(TMP, "web"), target_fps=15)
    mon = Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone(), allow_empty=True)
    app = DemoApp(mon, clips_dir=clips, zones_file=os.path.join(TMP, "zones.json"))
    import threading
    threading.Thread(target=mon.run, kwargs={"keep_alive": True}, daemon=True).start()
    srv = serve(app, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    try:
        assert call("/")[0] == 200 and b"Intruder Detector" in call("/")[1]
        code, body = call("/api/camera", {"source": "walker.avi"})
        name = json.loads(body)["name"]
        assert code == 200 and name == "walker"
        assert call("/api/camera", {"source": "../../etc/passwd"})[0] == 400            # only files inside clips/
        assert call("/api/camera", {"source": "C:/Windows/win.ini"})[0] == 400
        # zones: valid, invalid, and persisted
        z = {"camera": name, "zones": [{"name": "door", "kind": "restricted", "polygon": [[0.5, 0.3], [1, 0.3], [1, 1], [0.5, 1]]}]}
        assert call("/api/zones", z)[0] == 200
        assert call("/api/zones", {"camera": name, "zones": [{"kind": "x", "polygon": []}]})[0] == 400
        assert json.load(open(os.path.join(TMP, "zones.json")))[name][0]["name"] == "door"
        time.sleep(3)                                                                    # let it run: walker is inside the zone
        st = json.loads(call("/api/state")[1])
        assert st["can_edit"] and st["cameras"][0]["status"] == "online" and st["cameras"][0]["zones"][0]["name"] == "door"
        assert st["totals"]["events"] >= 1 and st["events"][0]["camera"] == "walker"
        snap = st["events"][0]["snapshot"]
        assert call(snap)[0] == 200 and call("/snap/..%2f..%2fwin.ini")[0] == 404        # no path traversal
        assert call("/api/night", {"camera": name, "on": True})[0] == 200 and mon.runners[name].night
        # live MJPEG delivers a decodable frame
        with urllib.request.urlopen(base + f"/video/{name}", timeout=10) as r:
            chunk = r.read(60000)
        assert b"image/jpeg" in chunk and b"\xff\xd8" in chunk
        # remove
        assert call("/api/camera/remove", {"name": name})[0] == 200 and name not in mon.runners
        # anyone who is not the host machine is read-only
        webapp.LOCAL_ADDRS = set()
        assert call("/api/state")[0] == 200 and not json.loads(call("/api/state")[1])["can_edit"]
        assert call("/api/camera", {"source": "walker.avi"})[0] == 403
        assert call("/api/zones", z)[0] == 403
    finally:
        webapp.LOCAL_ADDRS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
        app.stopping = True
        srv.shutdown()
        mon.stop.set()
        time.sleep(1)


class AlwaysLowAI:
    """Stand-in for Groq that calls everything harmless (slowly, like the real API)."""
    available = True
    calls = 0

    def triage(self, image, event):
        time.sleep(0.4)
        AlwaysLowAI.calls += 1
        return {"threat_level": "low", "description": "A person walking normally.", "reason": "test"}


def test_restricted_and_after_hours_always_alert_even_if_ai_says_low():
    from datetime import datetime
    from intruder.pipeline import Triage
    from intruder.rules import Event

    cfg = load_config(None, out_dir=os.path.join(TMP, "triage"), groq_min_interval=0)
    store = EventStore(cfg.out_dir)
    tri = Triage(cfg, store, live=True)
    tri.ai = AlwaysLowAI()
    sent_order = []
    real_send, real_notify = tri.alerter.send, tri.alerter.notify
    tri.alerter.send = lambda ev, snap: (sent_order.append(("alert", ev.type)), real_send(ev, snap))[1]
    tri.alerter.notify = lambda text: (sent_order.append(("ai-note", text)), real_notify(text))[1]
    img = os.path.join(TMP, "snap.jpg")
    cv2.imwrite(img, np.zeros((60, 80, 3), np.uint8))

    evs = []
    for typ in ("restricted_zone", "after_hours", "loitering", "possible_fall"):
        ev = Event(typ, 1, datetime(2026, 12, 13, 23, 30), "z", "high", f"{typ} test", snapshot_path=img, camera="cam")
        ev.id = store.add(ev)
        evs.append(ev)
        tri.submit(ev)
    t0 = time.time()
    while not any(k == "alert" for k, _ in sent_order) and time.time() - t0 < 3:
        time.sleep(0.02)
    first_alert_after = time.time() - t0
    tri.drain()

    by_type = {e.type: e for e in evs}
    assert by_type["restricted_zone"].alerted and by_type["after_hours"].alerted          # AI said low, still alerted
    assert not by_type["loitering"].alerted and not by_type["possible_fall"].alerted      # these ARE filtered by the AI
    assert tri.n_alerted == 2 and tri.n_suppressed == 2
    assert first_alert_after < 0.3, "always-alert events must not wait for the AI"        # AI call takes 0.4 s each
    assert sum(1 for k, _ in sent_order if k == "ai-note") == 2                          # the AI's opinion followed, twice
    assert any("normal activity" in t and "alert stands" in t for k, t in sent_order if k == "ai-note")
    rows = {r[0]: r[1:] for r in sqlite3.connect(store.path).execute("select type, alerted, ai_threat from events")}
    assert rows["restricted_zone"] == (1, "low") and rows["loitering"] == (0, "low")
    tri.close()
    store.close()


def test_groq_rate_limit_pauses_instead_of_hammering():
    from intruder.groq_ai import GroqTriage, parse_duration
    assert parse_duration("17.032s") == 17.032 and abs(parse_duration("54m43.2s") - 3283.2) < 1e-6 and parse_duration("1h2m") == 3720
    assert parse_duration("") == 0

    class Err(Exception):
        status_code = 429
        def __init__(self, msg, headers):
            super().__init__(msg)
            self.response = type("R", (), {"headers": headers})()

    calls = []

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    calls.append(1)
                    raise Err("Rate limit reached ... tokens per minute", {"x-ratelimit-reset-tokens": "17.0s"})

    cfg = load_config(None, groq_min_interval=0)
    ai = GroqTriage(cfg)
    ai.client = FakeClient()
    from datetime import datetime
    from intruder.rules import Event
    ev = Event("loitering", 1, datetime(2026, 12, 13, 14, 0), "z", "medium", "d")
    img = np.zeros((60, 80, 3), np.uint8)
    assert ai.triage(img, ev) is None and len(calls) == 1
    assert 15 < ai._blocked_until - time.time() < 20                 # paused ~17 s (Groq's own hint + 1)
    assert ai.triage(img, ev) is None and len(calls) == 1            # while paused: no further API calls at all
    assert GroqTriage._pause_seconds(Err("tokens per day (TPD): Limit 200000", {})) == 900   # daily limit: long pause


def test_openrouter_backup_takes_over_when_groq_is_rate_limited():
    import intruder.groq_ai as g
    from datetime import datetime
    from intruder.rules import Event

    class Err(Exception):
        status_code = 429
        response = type("R", (), {"headers": {}})()

    class DeadGroq:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    raise Err("tokens per day (TPD): Limit 200000")

    sent = []

    class Resp:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": '{"threat_level":"high","description":"person at the door","reason":"r"}'}}]}

    real_post = g.requests.post
    g.requests.post = lambda url, **kw: (sent.append((url, kw["json"]["model"], kw["headers"]["Authorization"])) or Resp())
    try:
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        os.environ["OPENROUTER_MODEL"] = "some/free-model:free"      # forced: no catalogue lookup in the test
        ai = g.GroqTriage(load_config(None, groq_min_interval=0))
        assert ai.fallback is not None and ai.available
        ai.client = DeadGroq()
        ev = Event("restricted_zone", 1, datetime(2026, 12, 13, 14, 0), "z", "high", "d")
        img = np.zeros((60, 80, 3), np.uint8)
        r = ai.triage(img, ev)                                      # Groq 429 -> OpenRouter answers
        assert r and r["threat_level"] == "high" and ai.last_provider == "openrouter"
        assert sent[0][0].endswith("/chat/completions") and sent[0][1] == "some/free-model:free"
        r = ai.triage(img, ev)                                      # Groq now paused: straight to OpenRouter
        assert r and len(sent) == 2
    finally:
        g.requests.post = real_post
        os.environ.pop("OPENROUTER_API_KEY", None)
        os.environ.pop("OPENROUTER_MODEL", None)


def test_phone_pushes_frames_and_appears_as_a_camera():
    import json
    import threading
    import urllib.error
    import urllib.request
    from intruder.webapp import DemoApp, serve

    cfg = load_config(None, out_dir=os.path.join(TMP, "phone"), target_fps=20, zone_min_seconds=0.2)
    mon = Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone(), allow_empty=True)
    app = DemoApp(mon, clips_dir=TMP, zones_file=os.path.join(TMP, "z2.json"))
    app.pair_key = "abc123"
    threading.Thread(target=mon.run, kwargs={"keep_alive": True}, daemon=True).start()
    srv = serve(app, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    img = np.zeros((240, 320, 3), np.uint8)
    cv2.rectangle(img, (100, 40), (180, 200), (255, 255, 255), -1)
    jpg = cv2.imencode(".jpg", img)[1].tobytes()

    def post(key, rot=0):
        req = urllib.request.Request(f"{base}/api/push/phone-1?key={key}", data=jpg,
                                     headers={"Content-Type": "image/jpeg", "X-Rotate": str(rot)})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert post("wrong") == 403 and "phone-1" not in mon.runners          # no key, no camera
        t0 = time.time()
        while time.time() - t0 < 12:                                         # the phone keeps streaming
            assert post("abc123", rot=90) == 200
            time.sleep(0.1)
            if "phone-1" in mon.runners and mon.runners["phone-1"].latest_frame is not None and \
                    mon.store.totals()["events"] >= 1:
                break
        r = mon.runners["phone-1"]
        assert r.latest_frame.shape[:2] == (320, 240), r.latest_frame.shape   # rotated 90 degrees: portrait
        assert mon.store.totals()["events"] >= 1                              # and it detects/alerts like any camera
        st = json.loads(urllib.request.urlopen(base + "/api/state").read())
        assert st["pair"]["key"] == "abc123" and st["cameras"][0]["name"] == "phone-1"
    finally:
        app.stopping = True
        srv.shutdown()
        mon.stop.set()
        time.sleep(1)


def test_new_camera_has_no_zones_and_incident_gets_clip_report_and_ai_zone():
    import json
    import threading
    import urllib.request
    from intruder.recorder import find_ffmpeg
    from intruder.webapp import DemoApp, serve

    cfg = load_config(None, out_dir=os.path.join(TMP, "evi"), target_fps=20, record_fps=20,
                      clip_pre_seconds=1, clip_post_seconds=1.0, fall_enabled=False)
    mon = Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone(), allow_empty=True)
    app = DemoApp(mon, clips_dir=TMP, zones_file=os.path.join(TMP, "z3.json"), empty_zones=True)
    app.pair_key = "k"
    threading.Thread(target=mon.run, kwargs={"keep_alive": True}, daemon=True).start()
    srv = serve(app, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    img = np.full((240, 320, 3), 60, np.uint8)
    jpg = cv2.imencode(".jpg", img)[1].tobytes()

    def call(path, body=None, headers=None):
        req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers=headers or {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(), dict(r.headers)

    def push():
        urllib.request.urlopen(urllib.request.Request(f"{base}/api/push/cam-x?key=k", data=jpg,
                               headers={"Content-Type": "image/jpeg"}), timeout=10).read()

    try:
        for _ in range(10):
            push(); time.sleep(0.05)
        t0 = time.time()
        while "cam-x" not in mon.runners and time.time() - t0 < 10:
            push(); time.sleep(0.1)
        st = json.loads(call("/api/state")[1])
        assert st["cameras"][0]["zones"] == []                                   # production: NO built-in zones
        assert st["cameras"][0]["record"] == "events"
        assert st["cameras"][0]["normal"]["state"] == "learning"                 # a new camera starts learning its normal by itself
        call("/api/baseline", {"camera": "cam-x", "action": "learn", "minutes": 5})
        bl = json.loads(call("/api/baseline?camera=cam-x")[1])
        assert bl["state"] == "learning" and bl["minutes"] == 5 and len(bl["heat"]) == 12 and len(bl["heat"][0]) == 16
        call("/api/record", {"camera": "cam-x", "mode": "continuous"})
        assert json.loads(call("/api/state")[1])["cameras"][0]["record"] == "continuous"
        call("/api/record", {"camera": "cam-x", "mode": "events"})
        # the AI outlines "the door": proposal only, nothing saved
        mon.triage.ai.ask = lambda image, prompt, max_tokens=250: \
            '{"zones":[{"name":"door","kind":"restricted","polygon":[[0.6,0.2],[0.9,0.2],[0.9,0.9],[0.6,0.9]]}]}'
        mon.triage.ai.client = object()
        r = json.loads(call("/api/zones/ai", {"camera": "cam-x", "description": "the door", "kind": "restricted"})[1])
        assert r["zones"][0]["name"] == "door"
        assert json.loads(call("/api/state")[1])["cameras"][0]["zones"] == []
        # an incident without any zone: night mode -> after-hours
        app.set_night("cam-x", True)
        ev = None
        t0 = time.time()
        while time.time() - t0 < 25:
            push(); time.sleep(0.08)
            evs = json.loads(call("/api/state")[1])["events"]
            if evs and evs[0]["clip"]:
                ev = evs[0]
                break
        assert ev and ev["type"] == "after_hours", "no event / clip"
        if find_ffmpeg():
            code, body, hdr = call(ev["clip"], headers={"Range": "bytes=0-99"})
            assert code == 206 and len(body) == 100 and hdr["Content-Range"].startswith("bytes 0-99/")
            time.sleep(2.5)                                                       # report is built after the clip
        code, body, hdr = call(f"/report/{ev['id']}.pdf")
        assert code == 200 and body.startswith(b"%PDF") and hdr["Content-Type"] == "application/pdf"
        assert json.loads(call("/api/footage?camera=cam-x")[1])["clips"]
    finally:
        app.stopping = True
        srv.shutdown()
        mon.stop.set()
        time.sleep(1)


def test_learn_normal_flags_unusual_location_speed_and_learns_from_feedback():
    from datetime import datetime, timedelta
    from intruder.baseline import Baseline
    cfg = load_config(None, baseline_min_seconds=5, loc_seconds=1.0, learn_hours=0, time_model_hours=1000)
    path = os.path.join(TMP, "base", "cam.json")
    b = Baseline(cfg, "cam", path)
    W, H = 640, 480
    wall0 = datetime(2026, 12, 14, 10, 0, 0)
    clock = {"t": 0.0}

    def step(box, tid=1):
        clock["t"] += 0.1
        ev = b.observe([Track(tid, box, 0.9)], clock["t"], wall0 + timedelta(seconds=clock["t"]), (W, H))
        return [e for e in ev]

    def stand(cx, cy, seconds, tid=1, bw=40, bh=100):
        out = []
        for i in range(int(seconds * 10)):
            x, y = cx + 8 * math.sin(i / 7.0), cy + 6 * math.cos(i / 9.0)       # small natural sway
            out += step((x - bw / 2, y - bh, x + bw / 2, y), tid)
        return out

    import math
    assert b.state == "off" and step((100, 100, 140, 200)) == []                 # not learning: silent
    b.start_learning(1.0)
    for i in range(14):                                                           # two minutes of ordinary life near the left
        stand(120 + (i % 3) * 30, 340 + (i % 2) * 40, 8.0, tid=100 + i)
    st = b.status()
    assert st["state"] == "armed" and st["progress"] == 1.0, st
    assert stand(150, 360, 6.0, tid=200) == []                                    # normal place: nothing
    evs = stand(560, 150, 4.0, tid=201)                                           # where nobody has ever been
    assert [e.type for e in evs] == ["unusual_location"] and evs[0].meta["kind"] == "location", evs
    assert b.G[int(150 / H * 12)][int(560 / W * 16)] < 1.0                      # and it was NOT learned as normal
    assert stand(560, 150, 20.0, tid=201) == []                                   # same person: no repeat spam
    # running: 3 body-heights per second (walking is ~1)
    out = []
    for i in range(20):
        x = 30 + i * 30                                                           # 300 px/s with a 100 px body = 3 body-heights/s
        out += step((x - 20, 380 - 100, x + 20, 380), tid=300)
    assert any(e.type == "unusual_speed" for e in out), "running was not flagged"
    # a person marks the unusual spot as a false alarm -> it becomes normal
    b.teach(evs[0].meta)
    assert stand(560, 150, 4.0, tid=400) == []
    # persistence
    b.save()
    b2 = Baseline(cfg, "cam", path)
    assert b2.state == "armed" and abs(b2.G.sum() - b.G.sum()) < 1.0 and len(b2.heat()) == 12
    # an empty camera never arms on time alone
    e = Baseline(cfg, "empty")
    e.start_learning(1.0)
    for i in range(700):
        clock["t"] += 0.1
        e.observe([], clock["t"], wall0, (W, H))
    assert e.status()["state"] == "learning" and e.status()["waiting_for_people"]


def test_owner_email_lock_and_cloud_backup_staging():
    import sqlite3
    from intruder.accounts import Accounts, AuthError
    from intruder.cloudsync import CloudSync
    acc = Accounts(os.path.join(TMP, "lock", "a.db"), owner_email="Boss@Corp.io")
    try:
        acc.register("thief@evil.io", "Mallory", "password123")
        assert False, "anyone could become the owner"
    except AuthError:
        pass
    tok, u = acc.register("boss@corp.io", "The Boss", "password123")             # case-insensitive match
    assert u["role"] == "owner" and tok
    # backup staging: consistent sqlite copies + capped file sets, nothing else (no .env, no tmp files)
    data, out = os.path.join(TMP, "sy", "data"), os.path.join(TMP, "sy", "out")
    os.makedirs(os.path.join(data, "baselines")); os.makedirs(os.path.join(out, "snapshots"))
    shutil_copy = __import__("shutil").copy
    acc._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil_copy(os.path.join(TMP, "lock", "a.db"), os.path.join(data, "accounts.db"))
    open(os.path.join(data, "zones.json"), "w").write("{}")
    open(os.path.join(data, ".env"), "w").write("SECRET=1")
    open(os.path.join(data, "baselines", "cam.json"), "w").write("{}")
    sqlite3.connect(os.path.join(out, "events.db")).execute("create table t(x)").connection.commit()
    open(os.path.join(out, "snapshots", "a.jpg"), "wb").write(b"jpg")
    cs = object.__new__(CloudSync)
    cs.data_dir, cs.out_dir = data, out
    stage = os.path.join(TMP, "sy", "stage")
    os.makedirs(stage)
    sig = cs._stage(stage)
    assert set(sig) == {os.path.join("data", "accounts.db"), os.path.join("data", "zones.json"),
                        os.path.join("data", "baselines", "cam.json"), os.path.join("out", "events.db"),
                        os.path.join("out", "snapshots", "a.jpg")}, sorted(sig)
    assert sqlite3.connect(os.path.join(stage, "data", "accounts.db")).execute("select count(*) from users").fetchone()[0] == 1


def test_public_cloud_mode_guest_limits_and_admin_key():
    import json
    import threading
    import urllib.error
    import urllib.request
    from intruder.webapp import DemoApp, serve

    clips = os.path.join(TMP, "pubclips")
    os.makedirs(clips)
    make_video("p.avi", frames=60, fps=30)
    os.replace(os.path.join(TMP, "p.avi"), os.path.join(clips, "a.avi"))
    cfg = load_config(None, out_dir=os.path.join(TMP, "pub"), target_fps=10)
    mon = Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone(), allow_empty=True)
    app = DemoApp(mon, clips_dir=clips, zones_file=os.path.join(TMP, "z3.json"), public=True, admin_key="sekret",
                  max_cameras=2)
    app.pair_key = "k1"
    threading.Thread(target=mon.run, kwargs={"keep_alive": True}, daemon=True).start()
    srv = serve(app, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None, admin=False, raw=None):
        h = {"Content-Type": "application/json"}
        if admin:
            h["X-Admin-Key"] = "sekret"
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=h), timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    try:
        st = call("/api/state")[1]
        assert st["public"] and st["can_edit"] and not st["admin"] and st["pair"]["key"] == "k1"
        assert call("/api/state", admin=True)[1]["admin"]
        # guests: no webcams / arbitrary URLs / test alerts; clips are fine
        assert call("/api/camera", {"source": "0"})[0] == 400
        assert call("/api/camera", {"source": "rtsp://10.0.0.1/x"})[0] == 400
        assert call("/api/test_alert", {})[0] == 403
        assert call("/api/test_alert", {}, admin=True)[0] == 200
        assert call("/api/camera", {"source": "a.avi", "name": "c1"})[0] == 200
        assert call("/api/camera", {"source": "a.avi", "name": "c2"})[0] == 200
        code, j = call("/api/camera", {"source": "a.avi", "name": "c3"})       # cap = 2
        assert code == 400 and "limited" in j["error"], (code, j)
        assert call("/api/camera", {"source": "a.avi", "name": "c3"}, admin=True)[0] == 200   # host may exceed it
        # pushed device camera: needs the pair key and respects the cap for guests
        img = np.zeros((120, 160, 3), np.uint8)
        jpg = cv2.imencode(".jpg", img)[1].tobytes()
        assert call("/api/push/device-x?key=nope", raw=jpg)[0] == 403
        code, j = call("/api/push/device-x?key=k1", raw=jpg)
        assert code == 400 and "limited" in j["error"]
    finally:
        app.stopping = True
        srv.shutdown()
        mon.stop.set()
        time.sleep(1)


def test_accounts_login_roles_and_gating():
    import json
    import threading
    import urllib.error
    import urllib.request
    from intruder.accounts import Accounts
    from intruder.webapp import DemoApp, serve

    cfg = load_config(None, out_dir=os.path.join(TMP, "acc"), target_fps=10)
    mon = Monitor(cfg, tracker_factory=lambda c: WalkerInRestrictedZone(), allow_empty=True)
    accts = Accounts(os.path.join(TMP, "acc", "accounts.db"))
    app = DemoApp(mon, clips_dir=os.path.join(TMP, "none"), zones_file=os.path.join(TMP, "z4.json"), public=True,
                  accounts=accts, require_login=True)
    srv = serve(app, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None, token=None):
        h = {"Content-Type": "application/json"}
        if token:
            h["Authorization"] = "Bearer " + token
        data = None if body is None else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=h), timeout=10) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    info = call("/api/info")[1]
    assert info["login"] and info["first_run"] and info["signup"]
    assert call("/api/state")[0] == 401 and call("/api/pair")[0] == 401        # everything is behind sign-in
    assert call("/api/camera", {"source": "x"})[0] == 401
    assert call("/api/auth/register", {"email": "bad", "name": "A B", "password": "longenough"})[0] == 400
    assert call("/api/auth/register", {"email": "a@b.io", "name": "Owner", "password": "short"})[0] == 400
    code, r = call("/api/auth/register", {"email": "Owner@Corp.io", "name": "Owner", "password": "correct horse"})
    assert code == 200 and r["user"]["role"] == "owner"
    tok = r["token"]
    assert call("/api/info")[1]["first_run"] is False
    st = call("/api/state", token=tok)[1]
    assert st["user"]["email"] == "owner@corp.io" and st["admin"] and st["login_required"]
    assert call("/api/pair", token=tok)[1]["key"] == app.pair_key
    code, r2 = call("/api/auth/register", {"email": "v@corp.io", "name": "Viewer", "password": "viewer pass"})
    assert code == 200 and r2.get("pending") and "token" not in r2               # waits for the owner
    assert call("/api/auth/login", {"email": "v@corp.io", "password": "viewer pass"})[0] == 400   # cannot sign in yet
    assert call("/api/state", token=tok)[1]["pending_users"] == 1
    assert [u["email"] for u in call("/api/state", token=tok)[1]["pending"]] == ["v@corp.io"]
    pend = [u for u in call("/api/users", token=tok)[1]["users"] if u["status"] == "pending"]
    assert len(pend) == 1 and pend[0]["email"] == "v@corp.io"
    assert call("/api/users/approve", {"id": pend[0]["id"]}, token=tok)[0] == 200
    assert call("/api/state", token=tok)[1]["pending_users"] == 0
    code, r2 = call("/api/auth/login", {"email": "v@corp.io", "password": "viewer pass"})
    assert code == 200 and r2["user"]["role"] == "viewer"
    vt = r2["token"]
    assert call("/api/users/approve", {"id": pend[0]["id"]}, token=vt)[0] == 403    # viewers cannot approve
    sv = call("/api/state", token=vt)[1]
    assert not sv["admin"] and not sv["can_edit"]
    assert call("/api/camera", {"source": "x"}, token=vt)[0] == 403 or call("/api/camera", {"source": "x"}, token=vt)[0] == 400
    assert call("/api/test_alert", {}, token=vt)[0] == 403                     # viewers cannot act
    assert call("/api/users", token=vt)[0] == 403
    users = call("/api/users", token=tok)[1]["users"]
    vid = [u for u in users if u["email"] == "v@corp.io"][0]["id"]
    assert call("/api/users/role", {"id": vid, "role": "admin"}, token=tok)[0] == 200
    assert call("/api/state", token=vt)[1]["admin"]
    assert call("/api/auth/login", {"email": "v@corp.io", "password": "nope nope"})[0] == 400
    assert call("/api/auth/register", {"email": "v@corp.io", "name": "Dup", "password": "viewer pass"})[0] == 400
    assert call("/api/auth/password", {"old": "viewer pass", "new": "new password 1"}, token=vt)[0] == 200
    assert call("/api/auth/login", {"email": "v@corp.io", "password": "new password 1"})[0] == 200
    assert call("/api/auth/logout", {}, token=vt)[0] == 200
    assert call("/api/state", token=vt)[0] == 401                              # logged-out token is dead
    # the database never stores the password or the raw token
    raw = open(os.path.join(TMP, "acc", "accounts.db"), "rb").read()
    assert b"correct horse" not in raw and tok.encode() not in raw
    srv.shutdown()
    app.stopping = True


def test_ai_zone_proposals_are_validated_and_clipped():
    from intruder.zone_ai import parse_zones, propose_zones
    txt = ('{"zones":[{"name":"Server Room!","kind":"restricted","polygon":[[0.1,0.1],[0.5,0.1],[0.5,0.6],[0.1,0.6]]},'
           '{"name":"tiny","polygon":[[0.1,0.1],[0.1001,0.1],[0.1,0.1001]]},'
           '{"name":"whole","polygon":[[0,0],[1,0],[1,1],[0,1]]},'
           '{"name":"boxy","kind":"watch","box":[0.6,0.6,1.4,0.9]},'
           '{"name":"bad","polygon":[["a","b"],[1,2],[3,4]]}]}')
    z = parse_zones("here you go: " + txt)
    assert [q["name"] for q in z] == ["Server_Room", "boxy"], z                 # tiny / whole-frame / garbage dropped
    assert z[1]["kind"] == "watch" and max(p[0] for p in z[1]["polygon"]) == 1.0   # clipped into the frame
    assert parse_zones("no json here") == [] and parse_zones('{"zones":[]}') == []

    class FakeAI:
        available = True
        last_provider = "openrouter"
        def ask(self, image, prompt, max_tokens=250):
            assert "the safe" in prompt and image.shape[0] > 0               # the manager's words reach the model
            return txt
    r = propose_zones(FakeAI(), np.zeros((120, 160, 3), np.uint8), "the safe", "restricted")
    assert len(r["zones"]) == 2 and r["provider"] == "openrouter"
    FakeAI.ask = lambda self, *a, **k: None
    try:
        propose_zones(FakeAI(), np.zeros((120, 160, 3), np.uint8), "x")
        assert False
    except RuntimeError:
        pass


def test_incident_clip_and_pdf_report_are_made():
    import threading
    from datetime import datetime
    from intruder.recorder import Recorder, find_ffmpeg
    from intruder.report import build_report
    from intruder.rules import Event
    from intruder.storage import EventStore
    if find_ffmpeg() is None:
        print("  (ffmpeg missing: skipped)")
        return
    out = os.path.join(TMP, "evidence")
    cfg = load_config(None, out_dir=out, record_fps=1000, clip_pre_seconds=2, clip_post_seconds=0.6)
    store = EventStore(out)
    snap = os.path.join(out, "snap.jpg")
    img = np.full((240, 320, 3), 80, np.uint8)
    cv2.rectangle(img, (100, 60), (180, 220), (0, 0, 255), 2)
    cv2.imwrite(snap, img)
    ev = Event("restricted_zone", 7, datetime.now(), "server_room", "high", "feet inside server_room", camera="cam1",
               snapshot_path=snap, meta={"path": [[0.3, 0.5, -4.0], [0.4, 0.7, -2.0], [0.45, 0.85, 0.0]], "frame": [320, 240],
                                        "seen_seconds": 4.0})
    ev.id = store.add(ev)
    store.update_ai(ev.id, "medium", "A person stands in the server room.")
    store.mark_alerted(ev.id)
    done = threading.Event()
    got = {}
    rec = Recorder(cfg, "cam1", on_clip=lambda ids, clip, keys: (got.update(ids=ids, clip=clip, keys=keys), done.set()))
    for i in range(30):
        f = img.copy()
        cv2.putText(f, str(i), (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
        rec.feed(f)
        time.sleep(0.02)
        if i == 20:
            rec.mark(ev.id)
    assert done.wait(15), "clip was not written"
    assert got["ids"] == [ev.id] and os.path.getsize(got["clip"]) > 1000 and got["clip"].endswith(".mp4")
    assert len(got["keys"]) >= 2
    store.set_clip([ev.id], got["clip"])
    pdf = build_report(store, ev.id, out, got["clip"])
    data = open(pdf, "rb").read()
    assert data.startswith(b"%PDF") and len(data) > 5000
    assert store.get(ev.id)["clip"] == got["clip"]
    rec.set_mode("off")
    assert not rec.usable


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"\n{len(fns)} tests passed")

