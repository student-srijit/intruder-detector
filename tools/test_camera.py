"""Check that a camera is reachable BEFORE wiring it into config.yaml.

    python tools/test_camera.py "rtsp://user:pass@192.168.1.10:554/stream2"
    python tools/test_camera.py 0                        # webcam

Prints resolution / real frame rate / latency, and saves test_frame.jpg (use it with tools/draw_zones.py).
If it fails, the most common causes are printed at the end.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import cv2  # noqa: E402

from intruder.sources import FrameSource, mask_url  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--seconds", type=float, default=8.0, help="how long to measure")
    ap.add_argument("--save", default="test_frame.jpg")
    a = ap.parse_args()
    src_arg = int(a.source) if a.source.isdigit() else os.path.expandvars(a.source)

    print(f"connecting to {mask_url(src_arg)} ...")
    t0 = time.time()
    src = FrameSource(src_arg, name="test", live=True, reconnect_min=1, reconnect_max=2, open_timeout=6)
    ok = src.start(wait=12)
    if not ok:
        src.stop()
        print("\nFAILED: no frame within 12 s. Check:")
        print("  * URL path: it differs per brand (Hikvision /Streaming/Channels/102, Dahua /cam/realmonitor?channel=1&subtype=1,")
        print("    TP-Link Tapo /stream1 or /stream2, Reolink /h264Preview_01_sub, generic ONVIF: look in the camera's web UI)")
        print("  * the camera's own RTSP setting is enabled, and you used the CAMERA password (not your cloud-app login)")
        print("  * special characters in the password must be URL-encoded (@ -> %40, # -> %23)")
        print("  * this PC is on the same network/VLAN as the camera:  ping <camera-ip>")
        print("  * Google Colab can NOT reach a camera on your home/office LAN. Run this on a PC inside the network.")
        sys.exit(1)
    first = time.time() - t0
    frame, seq = src.read(0)
    cv2.imwrite(a.save, frame)
    n, last, end = 0, seq, time.time() + a.seconds
    t_meas = time.time()
    while time.time() < end:
        got = src.read(last, timeout=1.0)
        if got:
            last = got[1]
            n += 1
    dur = time.time() - t_meas
    print(f"OK  {src.width}x{src.height}  first frame after {first:.1f}s  measured ~{n / dur:.1f} fps  "
          f"reconnects during test: {src.reconnects}")
    print(f"saved {a.save}")
    if src.width > 1920:
        print("tip: this looks like the MAIN stream. Use the camera's SUB stream (640x360..1280x720): the detector "
              "only needs ~5 fps, and it is much lighter on the network and the CPU/GPU.")
    src.stop()


if __name__ == "__main__":
    main()
