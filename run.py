"""CLI.

Video file (one-off analysis, annotated video + events):
    python run.py --source clip.mp4 --model yolov8n.pt
    python run.py --source clip.mp4 --sim-start "2026-12-13 23:30"      # demo the after-hours rule

Live CCTV (runs until Ctrl+C; reconnects on its own):
    python run.py --source "rtsp://user:pass@192.168.1.10:554/stream2" --name gate
    python run.py --source 0 --show                                      # webcam, live window
    python run.py --source rtsp://...cam1 --source rtsp://...cam2        # several cameras, default zones
    python run.py --cameras                                              # every camera in config.yaml (the real setup)
"""
import argparse
import os

from intruder.config import Camera, load_config
from intruder.sources import is_live_source


def main():
    ap = argparse.ArgumentParser(description="AI intruder detector for video files and CCTV streams")
    ap.add_argument("--source", action="append",
                    help="video file, webcam index, or rtsp:// / http:// stream. Repeat for several cameras")
    ap.add_argument("--name", action="append", help="camera name for each --source (default cam1, cam2, ...)")
    ap.add_argument("--cameras", action="store_true", help="run every enabled camera listed in the config file")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--model", help="e.g. yolov8s.pt (GPU) or yolov8n.pt (CPU)")
    ap.add_argument("--faces", action="store_true", help="enable authorized-face check")
    ap.add_argument("--no-groq", action="store_true")
    ap.add_argument("--sim-start", help="pretend the video starts at this time, e.g. '2026-12-13 23:30'")
    ap.add_argument("--out", default="out")
    ap.add_argument("--every", type=int, default=1, help="files: process every Nth frame")
    ap.add_argument("--target-fps", type=float, help="live: frames per second analysed per camera (default 5)")
    ap.add_argument("--max-frames", type=int, help="files only")
    ap.add_argument("--show", action="store_true", help="live preview window(s), press q to quit")
    a = ap.parse_args()

    over = {"out_dir": a.out, "process_every_n": a.every}
    if a.model:
        over["model"] = a.model
    if a.faces:
        over["faces_enabled"] = True
    if a.no_groq:
        over["groq_enabled"] = False
    if a.sim_start:
        over["simulated_start"] = a.sim_start
    if a.target_fps:
        over["target_fps"] = a.target_fps
    cfg = load_config(a.config, **over)

    sources = [int(s) if s.isdigit() else s for s in (a.source or [])]
    if not sources and not a.cameras:
        if not cfg.cameras:
            raise SystemExit("nothing to run: pass --source <file|rtsp://...|0>, or use --cameras with a "
                             "`cameras:` list in config.yaml")
        a.cameras = True

    # ---- one video file: classic batch run ----
    if len(sources) == 1 and not a.cameras and not is_live_source(sources[0]):
        src = sources[0]
        if not os.path.exists(src):
            raise SystemExit(f"file not found: {src}")
        from intruder.pipeline import Pipeline
        on_frame = None
        if a.show:
            import cv2

            def on_frame(img, _i):
                cv2.imshow("intruder-detector (q to quit)", img)
                return cv2.waitKey(1) & 0xFF != ord("q")

        pipe = Pipeline(cfg)
        try:
            pipe.run(src, max_frames=a.max_frames, on_frame=on_frame)
        finally:
            pipe.close()
        return

    # ---- live / multi-camera service ----
    from intruder.monitor import Monitor
    if sources:
        names = a.name or []
        cams = [Camera(names[i] if i < len(names) else f"cam{i + 1}", s) for i, s in enumerate(sources)]
        cfg.cameras = cams + ([] if not a.cameras else cfg.cameras)
    Monitor(cfg, show=a.show).run()


if __name__ == "__main__":
    main()
