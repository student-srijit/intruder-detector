"""Person detection + multi-object tracking (YOLO + ByteTrack via Ultralytics)."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Track:
    track_id: int
    xyxy: tuple   # (x1, y1, x2, y2) in pixels
    conf: float

    @property
    def anchor(self):
        """Feet position (bottom-center). Much better than box center for floor zones."""
        x1, y1, x2, y2 = self.xyxy
        return ((x1 + x2) / 2.0, y2)

    @property
    def width(self):
        return self.xyxy[2] - self.xyxy[0]

    @property
    def height(self):
        return self.xyxy[3] - self.xyxy[1]


def _fp16_kwargs() -> dict:
    """fp16 roughly doubles FPS on a T4. Ultralytics >= 8.4 renamed `half=True` to `quantize=16` (and warns on every
    frame if you use the old name); older versions only know `half`. Pick the right one for the installed version."""
    try:
        import ultralytics
        major, minor = (int(x) for x in ultralytics.__version__.split(".")[:2])
        return {"quantize": 16} if (major, minor) >= (8, 4) else {"half": True}
    except Exception:  # noqa: BLE001
        return {"half": True}


class PersonTracker:
    def __init__(self, cfg):
        import torch
        from ultralytics import YOLO

        self.cfg = cfg
        self.device = cfg.device or ("cuda:0" if torch.cuda.is_available() else "cpu")
        self.precision = _fp16_kwargs() if self.device.startswith("cuda") else {}
        self.model = YOLO(cfg.model)

    def reset(self):
        # Ultralytics keeps tracker state on the predictor; dropping it starts fresh track ids.
        self.model.predictor = None

    def __call__(self, frame: np.ndarray) -> list:
        res = self.model.track(
            frame,
            persist=True,
            classes=[0],  # COCO class 0 = person
            conf=self.cfg.conf,
            imgsz=self.cfg.imgsz,
            tracker=self.cfg.tracker,
            device=self.device,
            verbose=False,
            **self.precision,
        )[0]
        out = []
        boxes = res.boxes
        if boxes is None or boxes.id is None:
            return out
        ids = boxes.id.int().cpu().tolist()
        xyxy = boxes.xyxy.cpu().numpy()
        confs = boxes.conf.cpu().tolist()
        for tid, box, c in zip(ids, xyxy, confs):
            out.append(Track(int(tid), tuple(float(v) for v in box), float(c)))
        return out
