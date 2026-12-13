"""Optional face gate: known (authorized) vs unknown person, using InsightFace embeddings.

Enroll people by putting photos in  authorized_faces/<person_name>/*.jpg
If insightface is not installed, FaceGate simply reports itself unavailable.
"""
from __future__ import annotations

import os

import cv2
import numpy as np


class FaceGate:
    def __init__(self, cfg):
        self.cfg = cfg
        self.available = False
        self.db = {}            # name -> (n, 512) normalized embeddings
        self.identity = {}      # track_id -> name | "unknown"
        self.attempts = {}      # track_id -> failed match count
        self._reported = set()  # track ids already reported as unknown
        try:
            import onnxruntime as ort
            from insightface.app import FaceAnalysis
        except Exception as e:  # noqa: BLE001
            print(f"[faces] disabled ({e.__class__.__name__}: {e})")
            return
        cuda = "CUDAExecutionProvider" in ort.get_available_providers()
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if cuda else ["CPUExecutionProvider"]
        self.app = FaceAnalysis(name="buffalo_l", providers=providers)
        self.app.prepare(ctx_id=0 if cuda else -1, det_size=(320, 320))
        self._enroll(cfg.authorized_dir)
        self.available = True
        print(f"[faces] ready. enrolled: {', '.join(self.db) or 'nobody'}  (gpu={cuda})")

    # ---------- enrollment ----------
    def _enroll(self, root):
        if not os.path.isdir(root):
            return
        for person in sorted(os.listdir(root)):
            pdir = os.path.join(root, person)
            if not os.path.isdir(pdir):
                continue
            embs = []
            for fn in os.listdir(pdir):
                img = cv2.imread(os.path.join(pdir, fn))
                if img is None:
                    continue
                faces = self.app.get(img)
                if faces:
                    f = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
                    embs.append(f.normed_embedding)
            if embs:
                self.db[person] = np.stack(embs)

    # ---------- matching ----------
    def _match(self, emb):
        best_name, best = None, -1.0
        for name, mat in self.db.items():
            s = float((mat @ emb).max())
            if s > best:
                best_name, best = name, s
        return (best_name, best) if best >= self.cfg.face_threshold else (None, best)

    def update(self, tracks, frame, frame_idx):
        """Returns list of (track, name) for tracks newly judged *unknown* this call."""
        if not self.available:
            return []
        newly_unknown = []
        H, W = frame.shape[:2]
        for tr in tracks:
            tid = tr.track_id
            ident = self.identity.get(tid)
            if ident and ident != "unknown":
                continue
            if (frame_idx + tid) % self.cfg.face_every_n_frames:
                continue
            x1, y1, x2, y2 = tr.xyxy
            # faces live in the top of a person box; pad a bit
            bh = y2 - y1
            crop = frame[max(0, int(y1 - 0.05 * bh)):min(H, int(y1 + 0.45 * bh)),
                         max(0, int(x1)):min(W, int(x2))]
            if crop.size == 0 or min(crop.shape[:2]) < 40:
                continue
            faces = self.app.get(crop)
            if not faces:
                continue
            f = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
            name, _ = self._match(f.normed_embedding)
            if name:
                self.identity[tid] = name
            else:
                self.attempts[tid] = self.attempts.get(tid, 0) + 1
                if self.attempts[tid] >= self.cfg.unknown_after_attempts:
                    self.identity[tid] = "unknown"
                    if tid not in self._reported:
                        self._reported.add(tid)
                        newly_unknown.append(tr)
        return newly_unknown
