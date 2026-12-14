"""Entry point for a Hugging Face Space (Gradio-type Space, free CPU): restore the saved state, then start the service.

The Space only needs a process listening on port 7860; the console, the API and the phone app's endpoints are all served
by intruder/webapp.py. Settings come from the Space's secrets/variables (see tools/deploy_hf.py).
"""
import os
import signal
import sys

os.environ.setdefault("PORT", "7860")
os.environ.setdefault("INTRUDER_PUBLIC", "1")
os.environ.setdefault("REQUIRE_LOGIN", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
os.environ.setdefault("YOLO_CONFIG_DIR", "/tmp/Ultralytics")

DATA, OUT = "data", "demo_out"
from intruder.cloudsync import from_env  # noqa: E402

sync = from_env(DATA, OUT)
if sync:
    sync.restore()
    sync.start()

    def _bye(*_):
        sync.stop()
        os._exit(0)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, _bye)

sys.argv = ["demo.py", "--public", "--login", "--no-browser", "--keep", "--model", "yolov8n.pt", "--target-fps", "4",
            "--imgsz", "480", "--max-cameras", "6", "--out", OUT, "--data-dir", DATA]
import demo  # noqa: E402

demo.main()
