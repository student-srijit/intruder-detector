"""Draw restricted / watch zones on a real frame with the mouse, get YAML to paste into config.yaml.

    python tools/draw_zones.py --image test_frame.jpg              # from tools/test_camera.py
    python tools/draw_zones.py --source "rtsp://..."               # grabs one frame from the camera
    python tools/draw_zones.py --source clip.mp4

Keys:  left-click = add corner     r = finish polygon as RESTRICTED     w = finish as WATCH (loitering)
       u = undo last corner        c = clear all                        s = print YAML + save zones.yaml    q = quit
Needs a desktop (OpenCV window), so run it on your PC, not on Colab.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

COL = {"restricted": (40, 40, 230), "watch": (0, 200, 255)}


def zones_to_yaml(zones, indent="      ") -> str:
    """zones: [(name, kind, [(x, y) normalized])] -> YAML lines (valid under `zones:` of a camera or the top level)."""
    lines = []
    for name, kind, pts in zones:
        poly = ", ".join(f"[{x:.3f}, {y:.3f}]" for x, y in pts)
        lines.append(f"{indent}- name: {name}\n{indent}  kind: {kind}\n{indent}  polygon: [{poly}]")
    return "\n".join(lines)


def grab(args):
    if args.image:
        img = cv2.imread(args.image)
        if img is None:
            raise SystemExit(f"cannot read image {args.image}")
        return img
    from intruder.sources import FrameSource
    src_arg = int(args.source) if args.source.isdigit() else os.path.expandvars(args.source)
    src = FrameSource(src_arg, name="zones")
    if not src.start(wait=12):
        raise SystemExit("could not get a frame from the source (try tools/test_camera.py first)")
    frame = src.read(0)[0]
    src.stop()
    return frame


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--image")
    g.add_argument("--source")
    ap.add_argument("--out", default="zones.yaml")
    args = ap.parse_args()

    base = grab(args)
    H, W = base.shape[:2]
    scale = min(1.0, 1280 / W, 720 / H)             # fit on screen; coordinates are normalized so it does not matter
    base = cv2.resize(base, (int(W * scale), int(H * scale)))
    h, w = base.shape[:2]
    zones, cur = [], []

    def redraw():
        img = base.copy()
        ov = img.copy()
        for name, kind, pts in zones:
            poly = (np.array(pts) * [w, h]).astype(np.int32)
            cv2.fillPoly(ov, [poly], COL[kind])
            cv2.polylines(img, [poly], True, COL[kind], 2)
            cv2.putText(img, name, tuple(poly[0] + [6, 20]), cv2.FONT_HERSHEY_SIMPLEX, 0.6, COL[kind], 2)
        img = cv2.addWeighted(ov, 0.2, img, 0.8, 0)
        for i, (px, py) in enumerate(cur):
            cv2.circle(img, (px, py), 4, (255, 255, 255), -1)
            if i:
                cv2.line(img, cur[i - 1], (px, py), (255, 255, 255), 1)
        cv2.putText(img, "click corners | r=restricted w=watch u=undo c=clear s=save q=quit", (10, h - 12),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        cv2.imshow("draw zones", img)

    def on_mouse(ev, x, y, *_):
        if ev == cv2.EVENT_LBUTTONDOWN:
            cur.append((x, y))
            redraw()

    cv2.namedWindow("draw zones")
    cv2.setMouseCallback("draw zones", on_mouse)
    redraw()
    while True:
        k = cv2.waitKey(50) & 0xFF
        if k in (ord("r"), ord("w")):
            if len(cur) >= 3:
                kind = "restricted" if k == ord("r") else "watch"
                n = sum(1 for z in zones if z[1] == kind) + 1
                zones.append((f"{kind}_{n}", kind, [(x / w, y / h) for x, y in cur]))
                cur.clear()
            redraw()
        elif k == ord("u") and cur:
            cur.pop()
            redraw()
        elif k == ord("c"):
            zones.clear()
            cur.clear()
            redraw()
        elif k == ord("s") and zones:
            y = "zones:\n" + zones_to_yaml(zones, indent="  ")
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(y + "\n")
            print("\n--- top-level zones (all cameras) ---\n" + y)
            print("\n--- or under one camera in `cameras:` ---\n    zones:\n" + zones_to_yaml(zones, indent="      "))
            print(f"\nsaved {args.out}")
        elif k == ord("q") or cv2.getWindowProperty("draw zones", cv2.WND_PROP_VISIBLE) < 1:
            break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
