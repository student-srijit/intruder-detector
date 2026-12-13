"""Web console for demos: live annotated video, event feed with the AI verdict, camera health, and an in-browser
zone editor. Pure standard library (http.server), so it adds no dependencies.

    python demo.py --source 0 --source http://192.168.1.20:8080/video

Security: the page is read-only for everybody except the machine running it (127.0.0.1). With --lan, judges can
open the page on their own phones and watch, but only the host can add cameras, draw zones or press buttons.

Public (cloud) mode, `--public`: every client looks "remote" behind a proxy, so the host is identified by an
ADMIN_KEY instead. Visitors may play with the demo (add a clip, push their own device camera, draw zones, night
mode) but cannot add arbitrary URLs/webcams, cannot fire test alerts, and the camera count is capped.
"""
from __future__ import annotations

import json
import numpy as np
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import cv2

from .accounts import Accounts, AuthError
from .config import Camera, Zone
from .detector import Track
from .pipeline import annotate
from .recorder import safe as safe_cam
from .sources import get_feed, is_live_source, mask_url

WEB_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web"))
LOCAL_ADDRS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
APK_PATH = os.path.join(WEB_DIR, "IntruderGuard.apk")
VIDEO_EXT = (".mp4", ".avi", ".mov", ".mkv", ".webm")


def _safe_name(s: str) -> str:
    return re.sub(r"[^\w.-]+", "-", s.strip())[:40].strip("-") or "cam"


class DemoApp:
    def __init__(self, monitor, clips_dir: str = "demo_clips", zones_file: str = "demo_zones.json",
                 public: bool = False, admin_key: str = "", max_cameras: int = 4,
                 accounts: Accounts | None = None, require_login: bool = False, empty_zones: bool = False):
        self.mon = monitor
        self.empty_zones = empty_zones           # production: a new camera starts with NO zones (draw them or ask the AI)
        self.accounts = accounts                 # user database; None = the old open / key-based behaviour
        self.require_login = bool(accounts and require_login)
        self.public = public
        self.admin_key = admin_key
        self.max_cameras = max_cameras
        self.clips_dir = clips_dir
        self.zones_file = zones_file
        self.stopping = False
        self.pair_key = secrets.token_hex(3)      # the phone app must send this; printed by demo.py and shown to the host
        self.pair_host = ""
        self.open_pair = public          # the phone app fetches the key from /api/pair (public or --lan); False = type it in
        self._adding: set = set()
        self._saved_zones: dict = {}
        self._rec_file = zones_file + ".rec.json"
        self._saved_rec: dict = {}
        try:
            self._saved_rec = json.load(open(self._rec_file, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self._saved_rec = {}
        if os.path.exists(zones_file):
            try:
                self._saved_zones = json.load(open(zones_file, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                self._saved_zones = {}

    # ---------- sources ----------
    def clips(self) -> list:
        if not os.path.isdir(self.clips_dir):
            return []
        return sorted(f for f in os.listdir(self.clips_dir) if f.lower().endswith(VIDEO_EXT))

    def _resolve(self, text: str, restricted: bool = False):
        text = (text or "").strip()
        if not text:
            raise ValueError("choose or type a camera source")
        if restricted and not (text.lower().startswith("push://") or
                               os.path.isfile(os.path.join(self.clips_dir, os.path.basename(text)))):
            raise ValueError("on the public demo you can add a demo clip or stream your own device camera")
        if text.isdigit():
            return int(text), f"webcam{text}", False
        if text.lower().startswith("push://"):
            return text, _safe_name(text[7:]), False
        if is_live_source(text):
            host = re.sub(r"^\w+://(?:[^/@]*@)?", "", text).split("/")[0].split(":")[0]
            return text, _safe_name(f"cam-{host}"), False
        path = os.path.join(self.clips_dir, os.path.basename(text))      # only files inside demo_clips/
        if os.path.isfile(path):
            return path, _safe_name(os.path.splitext(os.path.basename(text))[0]), True
        raise ValueError("unknown source: use a webcam number (0), an http:// or rtsp:// URL, or a clip from the list")

    def _full(self) -> bool:
        return self.public and len(self.mon.runners) >= self.max_cameras

    def add_camera(self, text: str, name: str | None = None, admin: bool = True) -> str:
        source, default, loop = self._resolve(text, restricted=not admin)
        if self._full() and not admin:
            raise ValueError(f"demo is limited to {self.max_cameras} cameras: remove one first")
        base = _safe_name(name) if name else default
        final, i = base, 2
        while final in self.mon.runners:
            final, i = f"{base}-{i}", i + 1
        r = self.mon.add_camera(Camera(final, source, zones=self._zones_for(final), loop=loop))
        self._apply_rec(final, r)
        return final

    def _zones_for(self, name: str):
        if name in self._saved_zones:
            return [Zone(**z) for z in self._saved_zones[name]]
        return [] if self.empty_zones else None

    def _apply_rec(self, name: str, runner):
        mode = self._saved_rec.get(name)
        if mode:
            runner.rec.set_mode(mode)

    def remove_camera(self, name: str):
        self.mon.remove_camera(name)

    # ---------- phone camera (pushed frames) ----------
    def push_frame(self, name: str, frame):
        """A phone POSTed a frame. The first one makes the camera appear in the console by itself."""
        if (self.public and name not in self.mon.runners and name not in self._adding
                and len(self.mon.runners) + len(self._adding) >= self.max_cameras):
            raise ValueError(f"demo is limited to {self.max_cameras} cameras")
        get_feed(name).put(frame)
        if name not in self.mon.runners and name not in self._adding:
            self._adding.add(name)

            def add():
                try:
                    r = self.mon.add_camera(Camera(name, f"push://{name}", zones=self._zones_for(name)))
                    self._apply_rec(name, r)
                    print(f"  phone camera '{name}' connected")
                except Exception as e:  # noqa: BLE001
                    print(f"  could not add phone camera {name!r}: {e}")
                finally:
                    self._adding.discard(name)
            threading.Thread(target=add, daemon=True).start()

    # ---------- zones / night ----------
    def set_zones(self, name: str, raw: list):
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        zones = []
        for i, z in enumerate(raw or []):
            kind = z.get("kind")
            poly = z.get("polygon")
            if kind not in ("restricted", "watch") or not isinstance(poly, list) or len(poly) < 3:
                raise ValueError("each zone needs kind restricted|watch and at least 3 points")
            pts = [[min(1.0, max(0.0, float(x))), min(1.0, max(0.0, float(y)))] for x, y in poly]
            zones.append(Zone(_safe_name(str(z.get("name") or f"{kind}_{i + 1}")), kind, pts))
        r.set_zones(zones)
        self._saved_zones[name] = [{"name": z.name, "kind": z.kind, "polygon": z.polygon} for z in zones]
        with open(self.zones_file, "w", encoding="utf-8") as f:
            json.dump(self._saved_zones, f, indent=1)

    def set_record(self, name: str, mode: str):
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        r.rec.set_mode(mode)
        self._saved_rec[name] = mode
        with open(self._rec_file, "w", encoding="utf-8") as f:
            json.dump(self._saved_rec, f)

    def ai_zones(self, name: str, description: str, kind: str) -> dict:
        """Ask the vision AI to outline an area on the camera's current picture. Nothing is saved: the person confirms."""
        from .zone_ai import propose_zones
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        if kind not in ("restricted", "watch"):
            kind = "restricted"
        return propose_zones(self.mon.triage.ai, r.latest_frame, description, kind)

    def footage(self, name: str) -> dict:
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        segs = [dict(s_, url=f"/rec/{safe_cam(name)}/{s_['file']}") for s_ in r.rec.segments()]
        clips = [{"id": e["id"], "ts": e["ts"], "type": e["type"], "url": f"/clip/{os.path.basename(e['clip'])}"}
                 for e in self.mon.store.recent(200) if e.get("camera") == name and e.get("clip") and os.path.isfile(e["clip"])]
        return {"mode": r.rec.mode, "can_record": r.rec.ffmpeg is not None, "segments": segs[:60], "clips": clips[:30]}

    def set_baseline(self, name: str, action: str, minutes: float = 0.0):
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        if action == "learn":
            r.base.start_learning(minutes or 60.0)
        elif action == "stop":
            r.base.stop_learning()
        elif action == "reset":
            r.base.reset()
        else:
            raise ValueError("action must be learn, stop or reset")
        r.base.save()

    def teach_from_review(self, ev_id: int):
        """'False alarm' on an unusual-activity event: tell that camera's baseline it was normal."""
        ev = self.mon.store.get(ev_id)
        r = self.mon.runners.get((ev or {}).get("camera", ""))
        if ev and r and str(ev["type"]).startswith("unusual_"):
            try:
                r.base.teach(json.loads(ev.get("meta") or "{}"))
            except ValueError:
                pass

    def set_night(self, name: str, on: bool):
        r = self.mon.runners.get(name)
        if r is None:
            raise ValueError("no such camera")
        r.set_night(bool(on))

    # ---------- state ----------
    def state(self, can_edit: bool, admin: bool | None = None) -> dict:
        mon = self.mon
        cams = []
        for c in list(mon.cams):
            r = mon.runners.get(c.name)
            if r is None:
                continue
            st = r.stats()
            cams.append({
                "name": c.name,
                "source": f"webcam {c.source}" if isinstance(c.source, int) else (
                    os.path.basename(c.source) if not is_live_source(c.source) else mask_url(c.source)),
                "status": st["status"], "fps": round(st["fps"], 1), "people": r.n_people,
                "reconnects": st["reconnects"], "night": r.night, "loop": c.loop,
                "record": r.rec.mode, "can_record": r.rec.ffmpeg is not None, "normal": r.base.status(),
                "zones": [{"name": z.name, "kind": z.kind, "polygon": z.polygon} for z in r.cfg.zones],
            })
        events = []
        for e in mon.store.recent(30):
            snap = e.get("snapshot")
            events.append({
                "id": e["id"], "ts": e["ts"], "camera": e.get("camera") or "", "type": e["type"],
                "zone": e["zone"], "details": e["details"], "severity": e["severity"],
                "ai_threat": e["ai_threat"], "ai_description": e["ai_description"],
                "alerted": bool(e["alerted"]), "review": e["review"],
                "snapshot": f"/snap/{os.path.basename(snap)}" if snap else None,
                "clip": f"/clip/{os.path.basename(e['clip'])}" if e.get("clip") and os.path.isfile(e["clip"]) else None,
                "report": f"/report/{e['id']}.pdf" if e["alerted"] or e.get("report") else None,
            })
        any_runner = next(iter(mon.runners.values()), None)
        return {
            "cameras": cams, "events": events, "totals": mon.store.totals(), "clips": self.clips(),
            "can_edit": can_edit, "admin": can_edit if admin is None else admin, "public": self.public,
            "max_cameras": self.max_cameras,
            "pair": {"host": self.pair_host, "key": self.pair_key, "apk": os.path.isfile(APK_PATH)} if can_edit else None,
            "system": {"groq": mon.triage.ai.available, "groq_model": mon.cfg.groq_model,
                       "telegram": mon.triage.alerter.telegram, "model": mon.cfg.model,
                       "device": getattr(getattr(any_runner, "tracker", None), "device", "-")},
        }

    # ---------- video ----------
    def frame_jpeg(self, name: str, last_key, width: int = 960):
        r = self.mon.runners.get(name)
        if r is None:
            return None, None, True
        frame = r.latest_frame
        key = (id(frame), id(r.overlay), r.night)
        if frame is None or key == last_key:
            return None, last_key, False
        cached = r._jpg_cache.get(width)             # encode once, however many screens watch this camera
        if cached and cached[0] == key:
            return cached[1], key, False
        tracks, flagged, identities = r.overlay
        tracks = _project(tracks, r)
        hud = f"{name}   people: {r.n_people}" + ("   [night mode]" if r.night else "")
        vis = annotate(frame, r.cfg, tracks, flagged, identities, hud)
        h, w = vis.shape[:2]
        if w > width:
            vis = cv2.resize(vis, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 74])
        jpg = buf.tobytes() if ok else None
        if jpg:
            r._jpg_cache[width] = (key, jpg)
        return jpg, key, False


def _project(tracks, r):
    """The detector runs ~8x/s but the picture is ~25x/s: slide each box along its own velocity to 'now' so the
    boxes stay on the people instead of trailing behind them (that trailing is what looks like lag)."""
    prev, t_prev, t_cur = getattr(r, "overlay_prev", None), getattr(r, "overlay_prev_t", 0.0), getattr(r, "overlay_t", 0.0)
    if not tracks or not prev or not (0.03 < t_cur - t_prev < 1.0):
        return tracks
    dt_now = min(max(0.0, time.monotonic() - t_cur), 0.35)
    old = {p.track_id: p for p in prev}
    out = []
    for tr in tracks:
        p = old.get(tr.track_id)
        if p is None:
            out.append(tr)
            continue
        k = dt_now / (t_cur - t_prev)
        box = tuple(c + (c - o) * k for c, o in zip(tr.xyxy, p.xyxy))
        out.append(Track(tr.track_id, box, tr.conf))
    return out


def make_handler(app: DemoApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        # ---- helpers ----
        def _local(self) -> bool:
            return self.client_address[0] in LOCAL_ADDRS

        def _token(self) -> str:
            h = self.headers.get("Authorization", "")
            if h.lower().startswith("bearer "):
                return h[7:].strip()
            q = urlparse(self.path).query
            for part in q.split("&"):
                if part.startswith("t="):
                    return unquote(part[2:])
            return ""

        def _user(self):
            if not app.accounts:
                return None
            if not hasattr(self, "_u_cache"):
                self._u_cache = app.accounts.user_for(self._token())
            return self._u_cache

        def _admin(self) -> bool:
            """The host: a signed-in owner/admin, else ADMIN_KEY in public mode, else being on 127.0.0.1."""
            u = self._user()
            if u is not None and u["role"] in ("owner", "admin"):
                return True
            if app.admin_key and secrets.compare_digest(self.headers.get("X-Admin-Key", ""), app.admin_key):
                return True
            if app.require_login:
                return False
            return False if app.public else self._local()

        def _can_edit(self) -> bool:
            if app.require_login:
                return self._admin()
            return app.public or self._admin()

        def _need_login(self) -> bool:
            """True (and a 401 is sent) when accounts are required and nobody is signed in."""
            if app.require_login and self._user() is None and not self._admin():
                self._json({"error": "sign in required", "login": True}, 401)
                return True
            return False

        def _send(self, code, body: bytes, ctype="application/json", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _file(self, full: str, ctype: str, extra=None):
            """Static file with HTTP Range support (browsers and the Android player seek in video through it)."""
            size = os.path.getsize(full)
            a, b = 0, size - 1
            rng = self.headers.get("Range", "")
            code = 200
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    a = int(m.group(1))
                    b = int(m.group(2)) if m.group(2) else b
                else:
                    a = max(0, size - int(m.group(2)))
                b = min(b, size - 1)
                if a > b:
                    return self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(b - a + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=60")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            if code == 206:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.end_headers()
            with open(full, "rb") as f:
                f.seek(a)
                left = b - a + 1
                while left > 0:
                    chunk = f.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode())

        # ---- GET ----
        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            try:
                if path in ("/", "/index.html"):
                    with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                if path == "/api/info":            # lets the phone app recognise a server (LAN scan / typed link)
                    return self._json({"app": "intruder-guard", "version": 3, "public": app.public,
                                       "cameras": len(app.mon.runners), "login": app.require_login,
                                       "accounts": bool(app.accounts), "signup": bool(app.accounts and (
                                           app.accounts.allow_signup or app.accounts.count() == 0)),
                                       "first_run": bool(app.accounts and app.accounts.count() == 0)})
                if path == "/api/auth/me":
                    u = self._user()
                    if u is None:
                        return self._json({"error": "not signed in"}, 401)
                    return self._json({"user": app.accounts.public(u)})
                if path == "/api/users":
                    u = self._user()
                    if u is None or u["role"] != "owner":
                        return self._json({"error": "owner only"}, 403)
                    return self._json({"users": app.accounts.users(), "audit": app.accounts.recent_audit()})
                if path in ("/", "/index.html", "/app", "/IntruderGuard.apk"):
                    pass
                elif self._need_login():
                    return
                if path == "/api/pair":
                    if not (app.open_pair or (self._user() is not None and (not app.require_login or self._can_edit())) or self._admin()):
                        return self._json({"error": "pairing key is not shared on this server"}, 403)
                    return self._json({"key": app.pair_key})
                if path == "/api/state":
                    st = app.state(self._can_edit(), self._admin())
                    u = self._user()
                    st["user"] = app.accounts.public(u) if u is not None else None
                    st["login_required"] = app.require_login
                    if u is not None and u["role"] == "owner":
                        pend = app.accounts.pending()
                        st["pending_users"] = len(pend)
                        st["pending"] = pend[-5:]
                    return self._json(st)
                if path.startswith("/snap/"):
                    fn = os.path.basename(path[len("/snap/"):])
                    full = os.path.join(app.mon.cfg.out_dir, "snapshots", fn)
                    if fn and os.path.isfile(full):
                        with open(full, "rb") as f:
                            return self._send(200, f.read(), "image/jpeg")
                    return self._send(404, b"not found", "text/plain")
                out = app.mon.cfg.out_dir
                if path.startswith("/clip/"):
                    full = os.path.join(out, "clips", os.path.basename(path))
                    if os.path.isfile(full):
                        return self._file(full, "video/mp4")
                    return self._send(404, b"not found", "text/plain")
                if path.startswith("/rec/"):
                    parts = path.split("/")
                    full = os.path.join(out, "recordings", os.path.basename(parts[2]) if len(parts) > 3 else "", os.path.basename(path))
                    if len(parts) > 3 and os.path.isfile(full):
                        return self._file(full, "video/mp4")
                    return self._send(404, b"not found", "text/plain")
                if path.startswith("/report/") and path.endswith(".pdf"):
                    try:
                        ev_id = int(path[len("/report/"):-4])
                    except ValueError:
                        return self._send(404, b"not found", "text/plain")
                    ev = app.mon.store.get(ev_id)
                    if ev is None:
                        return self._send(404, b"no such event", "text/plain")
                    full = ev.get("report")
                    if not (full and os.path.isfile(full)):      # not made yet (or an old event): build it now
                        from .report import build_report
                        full = build_report(app.mon.store, ev_id, out, ev.get("clip"))
                        if full:
                            app.mon.store.set_report([ev_id], full)
                    if full and os.path.isfile(full):
                        return self._file(full, "application/pdf",
                                          {"Content-Disposition": f'inline; filename="incident_{ev_id}.pdf"'})
                    return self._send(500, b"could not build the report", "text/plain")
                if path == "/api/baseline":
                    r = app.mon.runners.get(parse_qs(urlparse(self.path).query).get("camera", [""])[0])
                    if r is None:
                        return self._json({"error": "no such camera"}, 404)
                    return self._json(dict(r.base.status(), heat=r.base.heat(), gw=16, gh=12))
                if path == "/api/footage":
                    return self._json(app.footage(parse_qs(urlparse(self.path).query).get("camera", [""])[0]))
                if path in ("/app", "/IntruderGuard.apk") and os.path.isfile(APK_PATH):
                    with open(APK_PATH, "rb") as f:
                        return self._send(200, f.read(), "application/vnd.android.package-archive",
                                          {"Content-Disposition": 'attachment; filename="IntruderGuard.apk"'})
                if path.startswith("/video/"):
                    try:
                        width = int(parse_qs(urlparse(self.path).query).get("w", ["960"])[0])
                    except ValueError:
                        width = 960
                    return self._mjpeg(path[len("/video/"):], min(1280, max(240, width)))
                return self._send(404, b"not found", "text/plain")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def _mjpeg(self, name, width=960):
            if name not in app.mon.runners:
                return self._send(404, b"no such camera", "text/plain")
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            last, last_sent = None, 0.0
            try:
                while not app.stopping:
                    jpg, last, gone = app.frame_jpeg(name, last, width)
                    if gone:
                        break
                    if jpg is None:
                        time.sleep(0.03)
                        continue
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                     + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    time.sleep(max(0.0, 1 / 20 - (time.time() - last_sent)))
                    last_sent = time.time()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

        # ---- POST (host machine only) ----
        def _push(self, name: str):
            """Phone app -> frame. Open to the LAN but guarded by the pairing key."""
            q = dict(p.split("=", 1) for p in (urlparse(self.path).query or "").split("&") if "=" in p)
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(min(n, 4_000_000))
            if not secrets.compare_digest(q.get("key", ""), app.pair_key):
                return self._json({"error": "wrong pairing key"}, 403)
            frame = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)
            if frame is None:
                return self._json({"error": "not a JPEG"}, 400)
            rot = int(self.headers.get("X-Rotate") or 0)
            frame = {90: lambda f: cv2.rotate(f, cv2.ROTATE_90_CLOCKWISE), 180: lambda f: cv2.rotate(f, cv2.ROTATE_180),
                     270: lambda f: cv2.rotate(f, cv2.ROTATE_90_COUNTERCLOCKWISE)}.get(rot, lambda f: f)(frame)
            app.push_frame(_safe_name(name), frame)
            return self._json({"ok": True})

        def _auth_post(self, path):
            if not app.accounts:
                return self._json({"error": "accounts are not enabled on this server"}, 404)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(n, 20_000)) or b"{}")
                ip = self.headers.get("CF-Connecting-IP") or self.client_address[0]
                dev = str(body.get("device", ""))
                if path == "/api/auth/register":
                    token, user = app.accounts.register(body.get("email"), body.get("name"), body.get("password"), dev)
                    if not token:
                        return self._json({"pending": True, "user": user,
                                           "message": "Request sent. The owner has to approve your account before you can sign in."})
                    return self._json({"token": token, "user": user})
                if path == "/api/auth/login":
                    token, user = app.accounts.login(body.get("email"), body.get("password"), dev, ip)
                    return self._json({"token": token, "user": user})
                u = self._user()
                if u is None:
                    return self._json({"error": "not signed in"}, 401)
                if path == "/api/auth/logout":
                    app.accounts.logout(self._token())
                    return self._json({"ok": True})
                if path == "/api/auth/password":
                    app.accounts.change_password(u["id"], body.get("old"), body.get("new"))
                    return self._json({"ok": True})
                if u["role"] != "owner":
                    return self._json({"error": "owner only"}, 403)
                if path == "/api/users/role":
                    app.accounts.set_role(u["email"], int(body["id"]), body.get("role", ""))
                    return self._json({"ok": True})
                if path == "/api/users/approve":
                    app.accounts.approve(u["email"], int(body["id"]))
                    return self._json({"ok": True})
                if path == "/api/users/remove":
                    app.accounts.remove(u["email"], int(body["id"]))
                    return self._json({"ok": True})
                return self._json({"error": "unknown endpoint"}, 404)
            except AuthError as e:
                return self._json({"error": str(e)}, 400)
            except (KeyError, ValueError, TypeError) as e:
                return self._json({"error": f"bad request: {e}"}, 400)

        def do_POST(self):
            if urlparse(self.path).path.startswith("/api/push/"):
                try:
                    return self._push(unquote(urlparse(self.path).path[len("/api/push/"):]))
                except (ValueError, KeyError) as e:
                    return self._json({"error": str(e)}, 400)
            ppath = urlparse(self.path).path
            if ppath.startswith("/api/auth/") or ppath.startswith("/api/users/"):
                return self._auth_post(ppath)
            if self._need_login():
                return
            admin = self._admin()
            if not (admin or (app.public and not app.require_login)):
                return self._json({"error": "read-only: only the machine running the demo can change things"}, 403)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                path = urlparse(self.path).path
                if path == "/api/camera":
                    return self._json({"name": app.add_camera(body.get("source", ""), body.get("name"), admin=admin)})
                if path == "/api/camera/remove":
                    app.remove_camera(body["name"])
                    return self._json({"ok": True})
                if path == "/api/zones":
                    app.set_zones(body["camera"], body.get("zones", []))
                    return self._json({"ok": True})
                if path == "/api/zones/ai":
                    try:
                        return self._json(app.ai_zones(body["camera"], body.get("description", ""), body.get("kind", "restricted")))
                    except RuntimeError as e:
                        return self._json({"error": str(e)}, 503)
                if path == "/api/baseline":
                    app.set_baseline(body["camera"], body.get("action", "learn"), float(body.get("minutes") or 0))
                    return self._json({"ok": True})
                if path == "/api/record":
                    app.set_record(body["camera"], body.get("mode", "events"))
                    return self._json({"ok": True})
                if path == "/api/night":
                    app.set_night(body["camera"], bool(body.get("on")))
                    return self._json({"ok": True})
                if path == "/api/review":
                    app.mon.store.set_review(int(body["id"]), body["review"])
                    if body["review"] == "false_alarm":
                        app.teach_from_review(int(body["id"]))
                    return self._json({"ok": True})
                if path == "/api/test_alert":
                    if not admin:
                        return self._json({"error": "only the host can send test alerts"}, 403)
                    al = app.mon.triage.alerter
                    al.notify("🔔 Test alert from the Intruder Detector demo console")
                    return self._json({"sent_to_telegram": al.telegram})
                return self._json({"error": "unknown endpoint"}, 404)
            except (KeyError, ValueError, TypeError) as e:
                return self._json({"error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{e.__class__.__name__}: {e}"}, 500)

    return Handler


def serve(app: DemoApp, host: str, port: int) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="web", daemon=True).start()
    return srv
