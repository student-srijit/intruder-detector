"""Reproducible evaluation on the 11 demo clips (demo_clips/): detection + tracking speed, and a controlled test of
the learn-normal anomaly model.  Writes eval_results.json.   Usage:  python tools/eval_clips.py
No Groq / OpenRouter / network is used; everything here is the local CPU pipeline."""
from __future__ import annotations

import glob
import json
import os
import sys
import time
from datetime import datetime, timedelta

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
from intruder.baseline import Baseline          # noqa: E402
from intruder.config import load_config         # noqa: E402
from intruder.detector import PersonTracker, Track   # noqa: E402

FPS = 8.0                                       # analysed frames per second (same as the live service)


def run_clip(tracker, path):
    cap = cv2.VideoCapture(path)
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, round(src_fps / FPS))
    tracker.reset()
    frames, ms, i = [], [], 0
    size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        if i % step == 0:
            t0 = time.perf_counter()
            tr = tracker(fr)
            ms.append((time.perf_counter() - t0) * 1000)
            frames.append(tr)
        i += 1
    cap.release()
    return frames, ms, size, src_fps / step


def shifted(frames, fn):
    return [[Track(t.track_id, fn(t.xyxy), t.conf) for t in fr] for fr in frames]


def replay(base, frames, size, fps, t0=0.0, wall0=None):
    wall0 = wall0 or datetime(2026, 12, 14, 10, 0, 0)
    out, t = [], t0
    for fr in frames:
        t += 1.0 / fps
        out += base.observe(fr, t, wall0 + timedelta(seconds=t), size)
    return out, t


def main():
    cfg = load_config(None)
    tracker = PersonTracker(cfg)
    tracker(np.zeros((480, 640, 3), np.uint8))               # warm-up
    rows, cache = [], {}
    cpath = os.path.join(ROOT, "data", "eval_cache.pkl")
    if os.path.isfile(cpath) and "--fresh" not in sys.argv:
        import pickle
        rows, cache = pickle.load(open(cpath, "rb"))
        print("loaded cached detections:", len(rows), "clips")
    for p in ([] if rows else sorted(glob.glob("demo_clips/*.mp4"))):
        name = os.path.splitext(os.path.basename(p))[0]
        frames, ms, size, fps = run_clip(tracker, p)
        cache[name] = (frames, size, fps)
        ids = {t.track_id for fr in frames for t in fr}
        rows.append(dict(clip=name, kind="normal" if name.startswith("NORMAL") else "intruder", frames=len(frames),
                         seconds=round(len(frames) / fps, 1), person_frames=round(100 * sum(1 for fr in frames if fr) / max(1, len(frames)), 1),
                         tracks=len(ids), ms_per_frame=round(float(np.mean(ms)), 1), res=f"{size[0]}x{size[1]}"))
        print(rows[-1], flush=True)

    if not os.path.isfile(cpath) or "--fresh" in sys.argv:
        import pickle
        os.makedirs(os.path.dirname(cpath), exist_ok=True)
        pickle.dump((rows, cache), open(cpath, "wb"))

    # ---- learn-normal: controlled test --------------------------------------------------------------------
    # learn on the FIRST half of each normal scene (looped to reach the learning minimum), then test on the unseen
    # SECOND half: genuine behaviour must not be flagged; the same half mirrored left-right (people appear where nobody
    # ever walked) and replayed at 3x speed are injected anomalies that should be flagged.
    anomaly = []
    for name in [n for n in cache if n.startswith("NORMAL")]:
        frames, size, fps = cache[name]
        W, H = size
        half = len(frames) // 2
        learn, test = frames[:half], frames[half:]
        c2 = load_config(None, baseline_min_seconds=15, loc_seconds=1.0, learn_hours=0, time_model_hours=1000)
        b = Baseline(c2, name)
        b.start_learning(1.0)
        t = 0.0
        for k in range(40):                                   # loop the learning half; new ids each loop
            lf = shifted(learn, lambda xy: xy)
            lf = [[Track(tr.track_id + 1000 * k, tr.xyxy, tr.conf) for tr in fr] for fr in lf]
            _, t = replay(b, lf, size, fps, t)
            if b.G.sum() >= c2.baseline_min_seconds * 1.5:
                break
        b.stop_learning()
        st = b.status()
        res = dict(scene=name, learn_person_seconds=round(float(b.G.sum()), 1), state=b.state)
        ev, t = replay(b, [[Track(tr.track_id + 50000, tr.xyxy, tr.conf) for tr in fr] for fr in test], size, fps, t + 5)
        res["held_out_genuine_events"] = len(ev)
        # injected anomaly 1: somebody stands for 4 s in the emptiest part of the picture (no learned person-time nearby)
        hs = [tr.height for fr in frames for tr in fr] or [H * 0.3]
        bh = min(float(np.median(hs)), H * 0.45); bw = bh * 0.4
        G = b.G
        GH_, GW_ = G.shape
        pad = np.pad(G, 1)
        nb = sum(pad[i:i + GH_, j:j + GW_] for i in range(3) for j in range(3))
        cy, cx = np.unravel_index(int(np.argmin(nb)), nb.shape)
        px, py = (cx + 0.5) / GW_ * W, (cy + 0.5) / GH_ * H
        py = min(H - 6, max(bh + 6, py))
        still = [[Track(80001, (px - bw / 2, py - bh, px + bw / 2, py), 0.9)] for _ in range(int(4 * fps))]
        ev, t = replay(b, still, size, fps, t + 5)
        res["unusual_spot_flagged"] = sorted({e.type for e in ev}) or []
        # injected anomaly 2: somebody runs across the picture at 5 body-heights per second for 3 s
        run = []
        rh = H * 0.18; rw = rh * 0.4                              # a person far enough away to stay in frame for ~1.5 s
        for k in range(int(3 * fps)):
            x = W * 0.05 + k * (5 * rh / fps)
            if x + rw > W * 0.95:
                break
            run.append([Track(80002, (x, H * 0.9 - rh, x + rw, H * 0.9), 0.9)])
        ev, t = replay(b, run, size, fps, t + 5)
        res["running_flagged"] = sorted({e.type for e in ev}) or []
        anomaly.append(res)
        print(res, flush=True)

    out = dict(date=datetime.now().isoformat(timespec="seconds"), model=cfg.model, imgsz=cfg.imgsz, conf=cfg.conf,
               analysed_fps=FPS, device=tracker.device, clips=rows, learn_normal=anomaly)
    with open(os.path.join(ROOT, "eval_results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    ms = [r["ms_per_frame"] for r in rows]
    print("mean ms/frame", round(float(np.mean(ms)), 1), "->", round(1000 / float(np.mean(ms)), 1), "fps max on", tracker.device)


if __name__ == "__main__":
    main()
