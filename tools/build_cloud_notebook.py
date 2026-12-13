"""Builds notebooks/cloud_console_colab.ipynb: the judge console running on a free Colab T4, reachable through a
public https link (Cloudflare quick tunnel, no account needed). Self-contained, like build_notebook.py.

    python tools/build_cloud_notebook.py
"""
import json
import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MODULES = ["config.py", "detector.py", "rules.py", "faces.py", "groq_ai.py", "storage.py", "alerts.py", "sources.py",
           "pipeline.py", "monitor.py", "accounts.py", "webapp.py", "recorder.py", "report.py", "zone_ai.py", "baseline.py"]
CLIPS = {"thief_window_31379": 31379, "NORMAL_workers_hallway_23696": 23696, "two_thieves_data_center_23703": 23703,
         "balaclava_steals_from_car_31363": 31363, "thief_steals_purse_street_31359": 31359}
cells = []


def md(t):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": t.strip("\n").splitlines(True)})


def code(t):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": t.strip("\n").splitlines(True)})


def read(rel):
    with open(os.path.join(ROOT, rel), "r", encoding="utf-8") as f:
        return f.read().rstrip("\n")


md("""
# AI Intruder Detector: public cloud console (Colab T4)

Runs the whole judge console on a free Colab GPU and prints a **public https link** anyone can open: no laptop server.
Judges can watch the demo clips, press **Use this device's camera** to stream their own phone/laptop camera, draw
restricted zones and see AI-filtered alerts.

1. Runtime -> GPU (T4). 2. Run cells top to bottom. 3. The **last cell keeps running** and prints your link: leave it
open (Colab stops the session ~12 h after start or when the cell is stopped).
""")

md("## 1. GPU + dependencies")
code("!nvidia-smi -L\n!pip -q install ultralytics groq pyyaml requests fpdf2 imageio-ffmpeg")

md("## 2. Project files")
code("import os\nos.makedirs('/content/intruder-detector/intruder', exist_ok=True)\nos.makedirs('/content/intruder-detector/web', exist_ok=True)\n%cd /content/intruder-detector")
code("%%writefile intruder/__init__.py\n" + read("intruder/__init__.py"))
for m in MODULES:
    code(f"%%writefile intruder/{m}\n" + read(f"intruder/{m}"))
code("%%writefile demo.py\n" + read("demo.py"))
code("%%writefile config.yaml\n" + read("config.yaml"))
code("%%writefile web/index.html\n" + read("web/index.html"))
code('''
import sys, importlib
for m in [m for m in sys.modules if m == "intruder" or m.startswith("intruder.")]:
    del sys.modules[m]
importlib.invalidate_caches()
print("files written")
''')

md("""
## 3. Keys
A small input box appears (VS Code: top-centre of the window). Paste and press Enter; Enter alone skips an optional one.
Keys stay in this runtime's memory only. Colab *Secrets* (key icon) with the same names are used automatically.
""")
code('''
import os, getpass, secrets

def ask(name, optional=True):
    if os.environ.get(name):
        return
    try:
        from google.colab import userdata
        v = userdata.get(name)
        if v:
            os.environ[name] = v
            return
    except Exception:
        pass
    v = getpass.getpass(f"{name}{' (optional, Enter to skip)' if optional else ''}: ")
    if v:
        os.environ[name] = v

ask("GROQ_API_KEY")
ask("TELEGRAM_BOT_TOKEN")
ask("TELEGRAM_CHAT_ID")
os.environ.setdefault("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
os.environ.setdefault("ADMIN_KEY", secrets.token_urlsafe(8))      # "Host login" on the page
os.environ.setdefault("PAIR_KEY", secrets.token_hex(3))
print("keys set:", [k for k in ("GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID") if os.environ.get(k)])
'''.strip())

md("## 4. Demo clips (free Mixkit stock footage) + tunnel tool")
code('''
import os, subprocess
os.makedirs("demo_clips", exist_ok=True)
CLIPS = %s
for name, vid in CLIPS.items():
    dst = f"demo_clips/{name}.mp4"
    if not os.path.exists(dst):
        subprocess.run(["curl", "-sL", "-m", "120", "-o", dst, f"https://assets.mixkit.co/videos/{vid}/{vid}-720.mp4"])
    ok = os.path.exists(dst) and os.path.getsize(dst) > 100_000
    if not ok and os.path.exists(dst):
        os.remove(dst)
    print(("ok   " if ok else "FAIL ") + name)
if not os.path.exists("web/IntruderGuard.apk"):          # lets judges download the Android app from the console page (/app)
    subprocess.run(["curl", "-sL", "-m", "120", "-o", "web/IntruderGuard.apk",
                    "https://github.com/student-srijit/intruder-detector/raw/main/web/IntruderGuard.apk"])
    if os.path.exists("web/IntruderGuard.apk") and os.path.getsize("web/IntruderGuard.apk") < 100_000:
        os.remove("web/IntruderGuard.apk")
if not os.path.exists("cloudflared"):
    subprocess.run(["curl", "-sL", "-o", "cloudflared",
                    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"], check=True)
    os.chmod("cloudflared", 0o755)
print("cloudflared:", subprocess.run(["./cloudflared", "--version"], capture_output=True, text=True).stdout.strip())
'''.strip() % json.dumps(CLIPS))

md("""
## 5. Start the console and print the public link
Leave this cell running. Alerts print below as they fire.
""")
code('''
import os, re, subprocess, sys, time, threading, urllib.request

PORT = 7860
have = [f for f in os.listdir("demo_clips") if f.endswith(".mp4")]
first = [f for f in ("thief_window_31379.mp4", "NORMAL_workers_hallway_23696.mp4") if f in have]
cmd = [sys.executable, "-u", "demo.py", "--public", "--no-browser", "--model", "yolov8s.pt", "--target-fps", "8",
       "--max-cameras", "5", "--out", "/content/demo_out", "--port", str(PORT)]
for f in first:
    cmd += ["--source", f]
env = dict(os.environ, PYTHONIOENCODING="utf-8")
srv = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, bufsize=1)

for _ in range(120):                                   # wait for the web server (model download + load)
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2)
        break
    except Exception:
        time.sleep(1)
else:
    raise RuntimeError("server did not start")

import queue

def open_tunnel(port):
    """Try Cloudflare, then localhost.run (plain ssh). Shows each tool's output if it fails, so we can see why."""
    attempts = [
        ("cloudflared", ["./cloudflared", "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{port}"],
         r"https://[a-z0-9-]+\\.trycloudflare\\.com"),
        ("localhost.run", ["ssh", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                           "-o", "ServerAliveInterval=30", "-R", f"80:127.0.0.1:{port}", "nokey@localhost.run"],
         r"https://[a-z0-9]+\\.lhr\\.life"),
    ]
    for name, cmd, pat in attempts:
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        except Exception as e:
            print(f"[{name}] could not start: {e}")
            continue
        q = queue.Queue()
        threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()   # also keeps the pipe drained
        log, t0 = [], time.time()
        while time.time() - t0 < 45:
            try:
                line = q.get(timeout=1)
            except queue.Empty:
                if p.poll() is not None:
                    break
                continue
            log.append(line.rstrip())
            m = re.search(pat, line)
            if m:
                return m.group(0), p
        p.terminate()
        print(f"[{name}] gave no link. Last output:\\n  " + "\\n  ".join(log[-8:] or ["(nothing)"]))
    return None, None

link, tun = open_tunnel(PORT)

print("=" * 66)
print("  PUBLIC LINK for judges :", link or "(tunnel failed: re-run this cell)")
print("  Host login key         :", os.environ["ADMIN_KEY"], "  (press 'Host login' on the page)")
print("  Phone/laptop camera    : open the link on the device, press 'Use this device's camera'")
print("=" * 66)
try:
    for line in srv.stdout:                            # stream server log (alerts) and keep the session busy
        print(line, end="")
finally:
    srv.terminate(); tun and tun.terminate()
'''.strip())

nb = {"cells": cells,
      "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4", "provenance": []},
                   "kernelspec": {"display_name": "Python 3", "name": "python3"}, "language_info": {"name": "python"}},
      "nbformat": 4, "nbformat_minor": 4}
out = os.path.join(ROOT, "notebooks", "cloud_console_colab.ipynb")
with open(out, "w", encoding="utf-8") as f:
    json.dump(nb, f, indent=1)
print("wrote", os.path.normpath(out), f"({len(cells)} cells)")
