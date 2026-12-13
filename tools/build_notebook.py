"""Builds notebooks/intruder_detector_colab.ipynb from the source files.

The notebook is SELF-CONTAINED: each module is embedded as a %%writefile cell, so it works on a
Colab T4 runtime (from VS Code or the browser) without cloning or uploading anything.

    python tools/build_notebook.py
"""
import json
import os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
MODULES = ["config.py", "detector.py", "rules.py", "faces.py", "groq_ai.py", "storage.py", "alerts.py", "sources.py",
           "pipeline.py", "monitor.py"]

cells = []


def md(text):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip("\n").splitlines(True)})


def code(text):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
                  "source": text.strip("\n").splitlines(True)})


def read(rel):
    with open(os.path.join(ROOT, rel), "r", encoding="utf-8") as f:
        return f.read().rstrip("\n")


md("""
# 🚨 AI Intruder Detector (Colab T4 + Groq)

**Pipeline:** video → YOLO person detection → ByteTrack tracking → zone / loiter / after-hours / fall rules
→ (optional) face check → **Groq vision AI triage** (threat vs. normal) → Telegram alert + SQLite log.

### Running this in VS Code on a Colab T4
1. Install the **Google Colab** extension in VS Code, open this `.ipynb`.
2. Top-right **Select Kernel → Colab → New Colab Server → GPU → T4**.
3. Run cells top to bottom. (If the runtime disconnects, just re-run from the top.)

You need a free **Groq API key** (https://console.groq.com/keys). Telegram is optional.
""")

md("## 1. Check the GPU")
code("!nvidia-smi -L\nimport torch; print('torch', torch.__version__, '| cuda:', torch.cuda.is_available())")

md("## 2. Install dependencies")
code("!pip -q install ultralytics groq supervision gdown pyyaml requests")

md("## 3. Write the project files onto the runtime")
code("import os\nos.makedirs('/content/intruder-detector/intruder', exist_ok=True)\n%cd /content/intruder-detector")
code("%%writefile intruder/__init__.py\n" + read("intruder/__init__.py"))
for m in MODULES:
    code(f"%%writefile intruder/{m}\n" + read(f"intruder/{m}"))
code("%%writefile config.yaml\n" + read("config.yaml"))
code('''
# The kernel keeps already-imported modules in memory. If you re-run this section after the code changed, drop the
# old copies so the files we just wrote are the ones used (otherwise: "unexpected keyword argument ..." errors).
import sys, importlib
for m in [m for m in sys.modules if m == "intruder" or m.startswith("intruder.")]:
    del sys.modules[m]
importlib.invalidate_caches()
print("project files written; stale modules cleared")
'''.strip())

md("""
## 4. API keys
Run the cell below. VS Code shows a **small input box at the top-centre of the window** for each key: paste it and press
Enter (Enter alone skips an optional one). Keys are typed hidden and stay only in this runtime's memory.
(Colab's file-upload widget does not work from VS Code, so there is no upload step. If you already put a `.env` file in
`/content/intruder-detector/` it is picked up automatically.) Never commit keys to git.
""")
code('''
import os, getpass
from intruder.config import load_dotenv
print("loaded from .env:", load_dotenv() or "nothing")

def ask(name, optional=False):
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

ask("GROQ_API_KEY", optional=True)      # without it alerts are rule-only (no AI false-alarm filter)
ask("TELEGRAM_BOT_TOKEN", optional=True)
ask("TELEGRAM_CHAT_ID", optional=True)
'''.strip())

md("""
### 4b. Pick your Groq vision model
Groq changes its model lineup, so list what your key can use and set `GROQ_VISION_MODEL` to a vision-capable one
(see https://console.groq.com/docs/vision).
""")
code('''
from groq import Groq
# Groq rotates its lineup; this is the vision-capable model that works on a free key today. Override via GROQ_VISION_MODEL.
os.environ.setdefault("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
if os.environ.get("GROQ_API_KEY"):
    ids = sorted(m.id for m in Groq().models.list().data)
    print("models on your key:\\n  " + "\\n  ".join(ids))
    if os.environ["GROQ_VISION_MODEL"] not in ids:
        print("\\nWARNING: that model is not on your key; pick a vision-capable id from the list above and set GROQ_VISION_MODEL")
else:
    print("No GROQ_API_KEY set: the run still works, with rule-based alerts only (no AI false-alarm filter).")
print("\\nusing:", os.environ["GROQ_VISION_MODEL"])
'''.strip())

md("""
## 5. Get a video
Options: (a) a direct URL, (b) a Google Drive share link (needs "anyone with link"), (c) a built-in sample.
Best demo footage: a clip of an empty corridor where a person walks into your restricted zone.
""")
code('''
import os, subprocess
VIDEO = "/content/input.mp4"
VIDEO_URL = ""      # e.g. "https://.../clip.mp4"
DRIVE_URL = ""      # e.g. "https://drive.google.com/file/d/<id>/view?usp=sharing"

if VIDEO_URL:
    subprocess.run(["wget", "-q", "-O", VIDEO, VIDEO_URL], check=True)
elif DRIVE_URL:
    import gdown; gdown.download(DRIVE_URL, VIDEO, quiet=False, fuzzy=True)
elif not os.path.exists(VIDEO):
    from supervision.assets import download_assets, VideoAssets
    VIDEO = download_assets(VideoAssets.PEOPLE_WALKING)   # sample clip
print("video:", VIDEO, os.path.getsize(VIDEO) // 1024, "KB")
'''.strip())

md("""
## 6. Zones
Zones are normalized polygons in `config.yaml` (x, y as fractions of width/height). Preview them on the first
frame and edit the polygons in the cell below until they cover the right floor area.
""")
code('''
import cv2, matplotlib.pyplot as plt
from intruder.config import load_config
from intruder.pipeline import draw_zones

ZONES = [
    {"name": "restricted_area", "kind": "restricted", "polygon": [[0.55, 0.30], [0.98, 0.30], [0.98, 0.98], [0.55, 0.98]]},
    {"name": "watch_area",      "kind": "watch",      "polygon": [[0.02, 0.55], [0.45, 0.55], [0.45, 0.98], [0.02, 0.98]]},
]
cfg = load_config("config.yaml", zones=ZONES)
cap = cv2.VideoCapture(VIDEO); ok, frame = cap.read(); cap.release()
plt.figure(figsize=(10, 6)); plt.imshow(cv2.cvtColor(draw_zones(frame.copy(), cfg), cv2.COLOR_BGR2RGB)); plt.axis("off")
'''.strip())

md("""
## 7. Configure + run
* `simulated_start`: pretend the clip starts at this time (so the **after-hours** rule can be demoed on daytime footage). Set to `None` to use the real clock.
* `faces_enabled`: needs `pip install insightface onnxruntime-gpu` and photos in `authorized_faces/<name>/` (see section 10).
""")
code('''
cfg = load_config(
    "config.yaml",
    zones=ZONES,
    model="yolov8s.pt",
    out_dir="out",
    simulated_start="2026-12-13 14:00:00",   # daytime -> after-hours rule stays quiet; use "...23:30:00" to test it
    groq_enabled=True,
    faces_enabled=False,
    process_every_n=1,
)
import shutil
shutil.rmtree("out", ignore_errors=True)    # fresh results each run (otherwise old events pile up in out/events.db)
from intruder.pipeline import Pipeline
pipe = Pipeline(cfg)
summary = pipe.run(VIDEO)
pipe.close()
summary
'''.strip())

md("## 8. Results: annotated video")
code('''
import subprocess
from IPython.display import HTML, Video
src, dst = "out/annotated.avi", "out/annotated.mp4"
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vcodec", "libx264", "-pix_fmt", "yuv420p", dst], check=True)
Video(dst, embed=True, width=800)
'''.strip())

md("## 9. Results: event log (what fired, what Groq said, what got suppressed)")
code('''
import sqlite3, pandas as pd
from IPython.display import Image, display
df = pd.read_sql("SELECT id,ts,type,track_id,zone,severity,ai_threat,ai_description,alerted FROM events", sqlite3.connect("out/events.db"))
pd.set_option("display.max_colwidth", 120)
display(df)
print(f"events={len(df)}  alerted={int(df.alerted.sum())}  suppressed-by-AI={int((df.alerted==0).sum())}")
for p in sorted(os.listdir("out/snapshots"))[:4]:
    display(Image(filename=f"out/snapshots/{p}", width=520))
'''.strip())

md("""
## 10. (Optional) Face gate: known vs unknown
Upload 3-5 clear photos per authorized person into `authorized_faces/<name>/`, then re-run section 7 with
`faces_enabled=True`. Anyone not matched is raised as `unknown_person`.
""")
code('''
!pip -q install insightface onnxruntime-gpu
os.makedirs("authorized_faces/alice", exist_ok=True)   # then put alice's photos here (e.g. via !wget or the file panel)
'''.strip())

md("## 11. Save results (download or Drive)")
code('''
!zip -qr out.zip out
try:
    from google.colab import files
    files.download("out.zip")
except Exception as e:
    print("Auto-download unavailable here; use the Colab file panel to grab /content/intruder-detector/out.zip", e)
# or:  from google.colab import drive; drive.mount('/content/drive'); !cp out.zip /content/drive/MyDrive/
'''.strip())

nb = {
    "cells": cells,
    "metadata": {
        "accelerator": "GPU",
        "colab": {"gpuType": "T4", "provenance": []},
        "kernelspec": {"display_name": "Python 3", "name": "python3"},
        "language_info": {"name": "python"},
    },
    "nbformat": 4,
    "nbformat_minor": 4,
}

os.makedirs(os.path.join(ROOT, "notebooks"), exist_ok=True)
out = os.path.join(ROOT, "notebooks", "intruder_detector_colab.ipynb")
with open(out, "w", encoding="utf-8") as f:
    json.dump(nb, f, indent=1)
print("wrote", os.path.normpath(out), f"({len(cells)} cells)")
