"""Judge-friendly demo console.  Live video + AI-filtered alerts + zone editor in the browser.

    python demo.py                                   # opens http://127.0.0.1:8000, add cameras / clips in the page
    python demo.py --source 0                        # laptop webcam
    python demo.py --source http://192.168.1.20:8080/video     # phone running "IP Webcam" (Android)
    python demo.py --source rtsp://user:pass@192.168.1.10:554/stream2      # real CCTV / NVR channel
    python demo.py --source thief_window_31379.mp4   # a clip from demo_clips/ (loops)
    python demo.py --lan                             # phones on your Wi-Fi can WATCH, and the phone app can stream to it

Secrets (GROQ_API_KEY, TELEGRAM_*) are read from .env.
"""
import argparse
import os
import shutil
import socket
import threading
import webbrowser

from intruder.accounts import Accounts
from intruder.config import load_config
from intruder.monitor import Monitor
from intruder.webapp import DemoApp, serve


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser(description="Intruder detector: demo console")
    ap.add_argument("--source", action="append", default=[],
                    help="webcam index, http(s):// or rtsp:// URL, or a file name in demo_clips/. Repeatable")
    ap.add_argument("--name", action="append", default=[], help="name for each --source")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--model", default="yolov8n.pt", help="yolov8n.pt (CPU laptop) or yolov8s.pt (GPU)")
    ap.add_argument("--target-fps", type=float, default=8.0, help="analysis frames/sec per camera")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--lan", action="store_true", help="listen on the network so others can watch (read-only)")
    ap.add_argument("--out", default="demo_out")
    ap.add_argument("--keep", action="store_true", help="keep events from the previous demo run")
    ap.add_argument("--clips", default="demo_clips")
    ap.add_argument("--key", help="pairing key for the phone app (default: random each run)")
    ap.add_argument("--public", action="store_true",
                    help="cloud mode: bind 0.0.0.0, host identified by ADMIN_KEY, visitors limited to clips + own camera")
    ap.add_argument("--strict-pair", action="store_true", help="do not hand the pairing key to the phone app automatically")
    ap.add_argument("--max-cameras", type=int, default=4)
    ap.add_argument("--login", action="store_true",
                    help="require an account (email + password) for everything: the console and the phone app")
    ap.add_argument("--demo-clips", action="store_true", help="with --login: still offer the sample clips")
    ap.add_argument("--open-signup", action="store_true", help="with --login: new accounts need no owner approval")
    ap.add_argument("--closed-signup", action="store_true", help="only the owner can add people (after the first account)")
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", "data"), help="where accounts.db lives (survives restarts)")
    ap.add_argument("--imgsz", type=int, default=0, help="detector input size (0 = config.yaml; 480 is faster on a CPU)")
    ap.add_argument("--no-groq", action="store_true")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    a.public = a.public or bool(os.environ.get("INTRUDER_PUBLIC"))
    if os.environ.get("PORT"):
        a.port = int(os.environ["PORT"])

    if not a.keep and os.path.isdir(a.out):
        shutil.rmtree(a.out, ignore_errors=True)       # every demo starts with an empty event list
    login = a.login or bool(os.environ.get("REQUIRE_LOGIN"))
    over = {"baseline_dir": os.path.join(a.data_dir, "baselines"), "learn_hours": 24.0 if login else 0.0,   # learned models survive restarts
            "out_dir": a.out, "model": a.model, "target_fps": a.target_fps, "after_hours_enabled": True,
            "after_hours_start": "22:00", "after_hours_end": "06:00"}
    if a.imgsz:
        over["imgsz"] = a.imgsz
    if a.no_groq:
        over["groq_enabled"] = False
    cfg = load_config(a.config, **over)

    mon = Monitor(cfg, allow_empty=True)
    accounts = Accounts(os.path.join(a.data_dir, "accounts.db"), allow_signup=not a.closed_signup,
                                         require_approval=not a.open_signup,
                        owner_email=os.environ.get("OWNER_EMAIL", "")) if login else None
    # a login (production-style) service shows only real cameras; sample clips are for the open demo console
    zones_file = os.path.join(a.data_dir, "zones.json")           # kept with the other saved state (backed up in the cloud)
    if not os.path.exists(zones_file) and os.path.exists("demo_zones.json"):
        os.makedirs(a.data_dir, exist_ok=True)
        shutil.copy("demo_zones.json", zones_file)
    app = DemoApp(mon, zones_file=zones_file, clips_dir=("" if login and not a.demo_clips else a.clips), public=a.public, admin_key=os.environ.get("ADMIN_KEY", ""),
                  max_cameras=a.max_cameras, accounts=accounts, require_login=login, empty_zones=login)
    key = a.key or os.environ.get("PAIR_KEY")
    if key:
        app.pair_key = key
    a.lan = True if a.lan or a.public or os.environ.get("INTRUDER_LAN") else a.lan
    app.pair_host = f"{lan_ip()}:{a.port}"
    app.open_pair = (a.lan or a.public) and not a.strict_pair and not login   # with accounts the key comes after sign-in
    host = "0.0.0.0" if a.lan else "127.0.0.1"
    serve(app, host, a.port)
    url = f"http://127.0.0.1:{a.port}"
    print(f"\n  Demo console:  {url}")
    if a.lan:
        print(f"  Judges' phones (same Wi-Fi), view only:  http://{lan_ip()}:{a.port}")
    if a.lan:
        print(f"  Phone app: install  http://{app.pair_host}/app  then enter address {app.pair_host} and key {app.pair_key}")
    print()

    for i, src in enumerate(a.source):
        try:
            name = app.add_camera(src, a.name[i] if i < len(a.name) else None)
            print(f"  added camera '{name}'")
        except Exception as e:  # noqa: BLE001
            print(f"  could not add {src!r}: {e}")
    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        mon.run(keep_alive=True)
    finally:
        app.stopping = True


if __name__ == "__main__":
    main()
