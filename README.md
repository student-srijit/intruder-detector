# AI Intruder Detector

Reduces human CCTV monitoring: only flagged, AI-vetted events reach a person.

```
video ─► YOLO person detect ─► ByteTrack IDs ─► rules ─► snapshot ─► Groq vision triage ─► Telegram alert
                                                  │  restricted zone / loitering /          │  low  = logged, NOT alerted
                                                  │  after-hours / possible fall /          │  med/high = alerted with AI summary
                                                  └  unknown face (optional)               └─► SQLite ─► Streamlit review dashboard
```

All free tier: Colab T4 (inference/training), Groq free API (AI triage), Telegram bot (alerts), SQLite, Streamlit.

## Run on a Colab T4 from VS Code (main path)
1. VS Code → install **Google Colab** extension → open `notebooks/intruder_detector_colab.ipynb`.
2. **Select Kernel → Colab → New Colab Server → GPU → T4**.
3. Run all cells. Paste your `GROQ_API_KEY` when asked (https://console.groq.com/keys). Telegram is optional.
4. Section 4b lists the models your Groq key can use. Pick a **vision** model (`GROQ_VISION_MODEL`).
   Groq rotates its lineup, so check https://console.groq.com/docs/vision if the default 404s.

The notebook is self-contained (it writes the package onto the runtime), so nothing to upload except your video.
After editing anything under `intruder/`, regenerate it: `python tools/build_notebook.py`.

## Run locally (CPU or your own GPU)
```bash
pip install -r requirements.txt
set GROQ_API_KEY=...            # optional; without it alerts are rule-only
python run.py --source clip.mp4 --model yolov8n.pt            # CPU: use the nano model
python run.py --source 0 --show                               # webcam, live window
python run.py --source clip.mp4 --sim-start "2026-12-13 23:30"  # demo the after-hours rule on a daytime clip
streamlit run dashboard.py -- --out out                        # review events, mark real / false alarm
python tests/test_rules.py && python tests/test_live.py       # rule + CCTV-layer tests, no model/camera needed
```

## Connect it to real CCTV (RTSP / IP cameras / NVR)
**Where to run it:** on a machine *inside the same network as the cameras* (a PC, mini-PC or Jetson; a GPU is nice,
`yolov8n.pt` on CPU manages ~5 fps per camera). **Google Colab cannot reach a camera on your LAN**, so Colab stays
the place to demo on clips and test the AI; the live system runs locally.

```bash
pip install -r requirements.txt
# 1. does the camera answer? (prints resolution + real fps, saves test_frame.jpg)
python tools/test_camera.py "rtsp://admin:PASSWORD@192.168.1.10:554/stream2"
# 2. draw restricted / watch zones on that frame with the mouse, paste the YAML it prints
python tools/draw_zones.py --image test_frame.jpg
# 3. quick try, one or several cameras
python run.py --source "rtsp://admin:PASSWORD@192.168.1.10:554/stream2" --name gate --show
# 4. the real setup: every camera in config.yaml
python run.py --cameras
streamlit run dashboard.py -- --out out        # live review + camera health (green/red)
```
`config.yaml` has a ready-to-uncomment `cameras:` block: name, URL (`${ENV_VAR}` keeps passwords out of the file),
and optional per-camera zones. Typical RTSP paths: Hikvision `/Streaming/Channels/102` (sub stream), Dahua
`/cam/realmonitor?channel=1&subtype=1`, Reolink `/h264Preview_01_sub`, Tapo `/stream2`. An NVR works the same
(one URL per channel). Use the camera's **sub stream**: low-res is all the detector needs and keeps the network light.

What makes it safe to leave running:
| Concern | What it does |
|---|---|
| Stream drops (Wi-Fi, reboot, half-dead TCP) | background grabber reconnects with backoff (1 s → 30 s); tracker state is reset after a gap |
| Falling behind real-time | the grabber keeps only the **newest** frame; analysis runs at `target_fps` (default 5) |
| One camera crashes | it is restarted on its own, the others keep going |
| Camera dies or is covered/unplugged | Telegram notice after `offline_alert_seconds`, and another when it returns |
| Alert spam / free-tier limits | one alert per zone entry, cooldowns, Telegram send throttle, Groq capped per hour (`groq_max_per_hour`; beyond it alerts are rule-only) |
| Disk filling up | no 24/7 video recording by default; snapshots + events older than `retention_days` are deleted (events you confirm as *real* are kept) |
| Credentials in logs | URLs are masked (`rtsp://***@host/...`) everywhere they are printed or stored |

**Run it at boot (Windows):** Task Scheduler → *Create Task* → trigger "At log on" → action
`python C:\path\to\intruder-detector\run.py --cameras` (set "Start in" to the project folder; set `GROQ_API_KEY`,
`TELEGRAM_*` and `CAMx_PASS` as user environment variables).

## Demo for judges: the live console
```bash
python demo.py                                   # opens http://127.0.0.1:8000
python demo.py --source 0                        # laptop webcam
python demo.py --source http://192.168.1.20:8080/video        # phone camera (see below)
python demo.py --source "rtsp://admin:PASS@192.168.1.10:554/stream2"   # real CCTV / NVR
python demo.py --source thief_window_31379.mp4   # a clip from demo_clips/ (loops forever)
python demo.py --lan                             # judges open http://<your-pc-ip>:8000 on their phones (view only)
```
One page with: live annotated video per camera, **draw restricted/watch zones with the mouse**, a **Night mode** button
(shows the after-hours rule in daylight), the event feed with each snapshot and the **AI verdict**, a counter of how many
events the AI **filtered out** (the false-alarm reduction), camera health, and Real / False-alarm review buttons.
Only the PC running it can change things; everyone else on `--lan` is view-only. Secrets come from `.env`.

### Live service with accounts (the real deployment mode)
```bash
python demo.py --public --login --no-browser     # accounts + sign-in, no sample clips, no dummy cameras
```
* **Sign-in:** the web console and the app both open on a sign-in screen. The **first account created becomes the owner**.
* **Owner approval:** later sign-ups are *pending* until the owner approves them (Team panel in the console, Settings → Team
  in the app). The owner gets a push notification ("<name> wants to join"), also when the app is closed.
* **Roles:** `owner` (everything + manage people), `admin` (zones, cameras, review, pairing), `viewer` (watch only).
* **Database:** SQLite `data/accounts.db` (git-ignored, survives restarts): users, sessions, audit log. Passwords are
  PBKDF2-HMAC-SHA256 (200k rounds, per-user salt); only a hash of the session token is stored; 6 wrong passwords lock that
  email/IP for 5 minutes. Flags: `--closed-signup` (nobody new can register), `--open-signup` (no approval step),
  `--demo-clips` (show the sample clips), `--data-dir`.
* **The app finds the backend by itself:** saved server → built-in default → `backend.json` in this repo → LAN scan.
  After each public-link change run `python tools/publish_backend.py <https-link> --push` so installed apps follow it.
  (Tapping the logo 5 times opens a hidden manual-connect screen for IT admins.)
* **Public link:** `cloudflared tunnel --url http://127.0.0.1:7860` (free quick tunnel; the link changes on every restart and
  the service is only up while the host machine is on).
* **Telegram:** put `TELEGRAM_BOT_TOKEN` in `.env`, send `/start` to your bot, then `python tools/get_telegram_chat_id.py --test`
  saves the chat id and sends a test message. Restart the server afterwards.

### Evidence footage, AI-drawn zones and PDF incident reports
* **No zones by default.** In the live service a new camera starts with no zones at all. Mark the protected area by hand,
  or **tell the AI**: type "the door on the left" / "around the safe" (web console: *AI zones* bar under each camera; app:
  *Live view → AI zones*) and the vision AI draws the boundary on the live picture. Leave the text empty and it finds
  sensitive areas by itself (doors, windows, safes, counters, server racks). You see the outline first and keep or undo it.
  (The frame is sent with a labelled 0.0-1.0 grid so the model can be accurate; works through Groq and the OpenRouter backup.)
* **Footage you can store.** Per camera: *incidents only* (default: a clip from 8 s before to 12 s after every alert, mp4),
  *record all the time* (5-minute segments, deleted after `recording_days` / above `recording_max_gb`), or *off*.
  Needs ffmpeg (on PATH, or the bundled `imageio-ffmpeg`). Clips and recordings play in the web console and the app.
* **PDF incident report, only when something unusual is flagged.** After an alerted incident the server builds a PDF:
  timestamp, what the rule saw, the AI's assessment, the snapshot with the person's **movement trail**, keyframes from the
  clip, the incident timeline, and **SHA-256 hashes** of the evidence files (proof they were not edited). The PDF and the
  clip are also sent to Telegram. Open it from any alert in the console (*Report (PDF)*) or the app (*Incident report*).
* **Smoother picture:** boxes are slid along their motion to the current frame and every frame is encoded once for all
  viewers (the thumbnails use a smaller size), so the overlay no longer trails the people.

### Learn normal: anomaly detection with no zones
Every camera learns **its own normal** from what it sees and then flags what does not fit (`baseline.py`):
* **Where** people normally are (a 16x12 floor heatmap per part of the day) -> `unusual_location`: somebody in a spot nobody
  has used during the learned normal (a few seconds of dwell are required, once per person).
* **When** (share of activity per 4-hour part of the day, used after 24 h of learning) -> `unusual_time`.
* **How fast** (body-heights per second; walking is ~1) -> `unusual_speed`: running or sudden fast movement. A site where
  people run a lot (gym) raises its own limit automatically.
New cameras of the live service start a 24 h learning session by themselves; or choose 5 min (demo) / 1 h / 24 h / 1 week
(web: *Learn normal* button under each camera, with a "show learned normal on the picture" heatmap; app: Live view -> Learn
normal). Nothing unusual is flagged while it is still learning, and a camera that sees no people keeps learning until it has.
Safeguards: anomalies are **never** learned as normal, a spot nobody has used stays unusual however long somebody lingers, and
marking an anomaly **False alarm** teaches the model that it was normal (human in the loop). Anomalies go through the same AI
triage and PDF report as everything else. Models are kept in `data/baselines/` and survive restarts.

### Android app "Intruder Guard" 3.2 (APK): monitor + phone-as-camera
`web/IntruderGuard.apk` (source in `android/`, plain Java, no dependencies). **No server address or codes to type:** the
app finds the service by itself, you just sign in (or create the owner account on first run). A 401 from the server signs
you out cleanly; the app remembers the server and reconnects on its own. Manual connect (`intruderguard://connect?url=`)
still works for private LAN setups.
- **Home**: all-clear / camera-offline status, stats (events, alerts, filtered by AI), live thumbnails, recent alerts.
- **Alerts**: filterable list with snapshots and the AI verdict; tap for details and **Real / False alarm** feedback.
- **Cameras**: live annotated video of every camera (zones + boxes), full-screen view, night mode, full web console.
- **This phone**: stream this phone's camera (back/front, quality presets) as a camera of its own; keeps running with the
  screen off (foreground service). Shows an instant on-device live preview plus what the AI sees; warns if the image is
  almost black (covered / dark).
- **Settings**: account (change password, sign out), service status, Team (owner: approve/reject, roles, remove), advanced.
- **Notifications**: push alert with the snapshot when the AI confirms a threat, and join requests for the owner, also when
  the app is closed (the background service polls; no Firebase needed).
Install: open `http://<laptop-ip>:8000/app` on the phone (start the server with `python demo.py --lan`; allow "unknown
sources"), or use "Get the Android app" on the console page. Rebuild: `cd android`, Gradle `assembleDebug`, copy
`app/build/outputs/apk/debug/app-debug.apk` to `web/IntruderGuard.apk`. Tested on an Android 16 emulator (backend discovery,
sign-up/sign-in, live video, phone-camera streaming, join-request notification) and used on a real phone for the camera
stream. `--strict-pair` turns the automatic
key hand-out off. For rehearsals use `python demo.py --no-groq` to save the free AI quota.

**Cameras you can use**
| Source | How |
|---|---|
| Laptop webcam | `--source 0` |
| Android phone | install an IP-camera app (e.g. *IP Webcam*), press Start server, it shows `http://<phone-ip>:8080`. Use `http://<phone-ip>:8080/video` |
| Any phone as a USB-style webcam | apps such as *DroidCam*, *Iriun Webcam* or *Camo* make the phone appear as webcam `1` on the PC: `--source 1` |
| Real CCTV / NVR | `rtsp://user:pass@ip:554/<path>` (sub stream), test with `tools/test_camera.py` first |
| Demo clips | `demo_clips/` (11 free Mixkit clips: thieves, a masked intruder, a camera-tamper scene, and 2 normal-activity controls; see `demo_clips/SOURCES.md`) |

Phone and PC must be on the same network. **Venue Wi-Fi often isolates devices from each other: use your phone's hotspot
(connect the laptop to it) or a small travel router.** Have the clips ready as a fallback if the network misbehaves.

**3-minute script:** (1) show the live feed, draw a restricted zone with the mouse; (2) walk into it: an event appears,
the AI describes what it sees, rates it, and a Telegram alert hits a judge's phone; (3) draw a **watch** zone and stand in it like a normal visitor: after 8 s a loitering event appears, the AI sees nothing
suspicious, filters it and the "filtered out" counter goes up (restricted-zone and after-hours events are never filtered); (4) press **Night mode** and step in front of the
camera: after-hours alert; (5) pull the camera's network or cover it: camera shows offline, Telegram warns; (6) open the page
on a judge's phone via `--lan`.

## What "suspicious" means here
| Event | Trigger |
|---|---|
| `restricted_zone` | a person's **feet** are inside a restricted polygon for ≥ 0.5 s (once per entry) |
| `loitering` | stays in a watch polygon > `loiter_seconds` |
| `after_hours` | any person during the off-hours window (once per track) |
| `possible_fall` | box wider than tall for > 1.5 s |
| `unknown_person` | face not in `authorized_faces/<name>/` (optional, `faces_enabled`) |

Then **Groq triage** looks at the snapshot and rates the event `low / medium / high`.
* **`restricted_zone` and `after_hours` always alert, immediately** (`always_alert_types` in `config.yaml`). The rule is the
  policy ("nobody should be here"), and a calm trespasser looks harmless to an AI, so it is never allowed to veto these.
  The alert does not wait for the AI; the AI's rating and one-sentence description follow as a second message.
* **Everything else** (loitering, possible fall, ...) is decided by the AI: `low` is logged but not alerted, which is where
  the false-alarm reduction comes from.
Reviewing events in the dashboard (✅ real / ❌ false alarm) gives you a precision number for the report.

## Layout
```
intruder/   config, sources (RTSP reader), detector (YOLO+ByteTrack), rules, faces, groq_ai, alerts, storage,
            pipeline (Triage + CameraRunner), monitor (multi-camera service), accounts (users, roles, sessions, audit),
            webapp (console + API server)
run.py      CLI            demo.py + web/  judge demo console       dashboard.py  Streamlit review UI + camera health      config.yaml  zones, cameras, thresholds
notebooks/  Colab notebook (generated)      tests/  rule + CCTV-layer tests      tools/  test_camera, draw_zones, build_notebook
```

## Telegram setup (2 min)
@BotFather → `/newbot` → token into `.env` as `TELEGRAM_BOT_TOKEN`. Send `/start` to your bot, then run
`python tools/get_telegram_chat_id.py --test` (writes `TELEGRAM_CHAT_ID` to `.env` and sends a test message).

## Known limits (say these in the report)
It analyses frames, it does not record: keep your NVR/DVR for evidence footage (alerts carry a snapshot). Fall detection is a bbox heuristic (use pose for better); low light and heavy occlusion hurt detection; the face
gate needs frontal faces ≥ ~40 px; Groq free tier is rate-limited, so calls are throttled and capped per run
(`groq_max_per_run`). Store face photos only with consent.

## Run in the cloud (no laptop needed)

**Free and always on: Oracle Cloud "Always Free" VM** (4 ARM cores, 24 GB, own disk). Step-by-step in
[`deploy/ORACLE.md`](deploy/ORACLE.md): create the VM, open ports 80/443, run `deploy/vm_setup.sh`. You get an https
link, a service that survives crashes and reboots, and state on a real disk. Nothing runs on your laptop.

**No cloud account at all: self-running laptop service.** `python tools/run_service.py` runs the server and a free Cloudflare
tunnel, restarts either one if it dies or stops answering, keeps the computer awake while it runs, **publishes every new
public link to `backend.json` on GitHub** (through the GitHub CLI, so installed apps find the service by themselves) and
sends the link to your Telegram. `powershell -ExecutionPolicy Bypass -File tools/install_autostart.ps1` makes it start
hidden every time you sign in to Windows (remove with `-Remove`). Logs: `logs/service.log`, `logs/server.log`. The laptop
must be on, awake and online; closing the lid may sleep it depending on your power plan.

**Students without a card: Azure for Students** ($100 credit, no credit card, college email): step-by-step in
[`deploy/AZURE.md`](deploy/AZURE.md); the same `deploy/vm_setup.sh` works on any Ubuntu VM.

**Free route: Colab T4 + public link.** Open `notebooks/cloud_console_colab.ipynb` (rebuild with
`python tools/build_cloud_notebook.py`), pick a T4 runtime, run all cells; the last one prints a public https link
(Cloudflare quick tunnel) and the host key, and keeps running while the demo is up.

**Alternative: Hugging Face Space.** Hugging Face now requires a PRO plan ($9/month) for Gradio and Docker Spaces (only static pages are free); `python tools/deploy_hf.py` deploys there, backing the state up to a private dataset repo (`intruder/cloudsync.py`). The server runs YOLO + the AI filter + Telegram alerts; cameras reach it as
looping demo clips or as a **device camera pushed from any phone/laptop browser** ("Use this device's camera" button,
needs HTTPS, which Spaces provide) or the Android app. A cloud server cannot open a webcam or a LAN CCTV by itself:
for a real site, run `run.py --cameras` on a small box on that network instead.

    python tools/deploy_hf.py --dry-run     # list what would be uploaded (never .env / notebooks / android sources)
    python tools/deploy_hf.py               # uses your `huggingface-cli login`; sets Space secrets from .env

Visitors can add a clip, stream their own camera, draw zones; only the host (ADMIN_KEY, "Host login" button) can send
test alerts and add arbitrary sources. Camera count is capped (3) because the free tier has 2 CPU cores.
