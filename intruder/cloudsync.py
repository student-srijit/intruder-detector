"""Keep the service's state when a free cloud host restarts (Hugging Face Spaces lose their disk).

State is mirrored to a PRIVATE Hugging Face dataset repo: accounts (users, sessions, audit), learned normals, zones,
and the alert history (events + the newest snapshots and reports). On start it is restored before anything opens a
database; while running it is backed up every few minutes, and once more on shutdown. Only changed files are uploaded.
Needs env: HF_TOKEN (write access to the repo) and PERSIST_REPO ("user/name").
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
import threading
import time

KEEP_SNAPSHOTS, KEEP_REPORTS = 300, 60


def _sqlite_copy(src: str, dst: str):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    a = sqlite3.connect(src, timeout=15)
    b = sqlite3.connect(dst)
    try:
        a.backup(b)                      # a consistent copy even while the service is writing (WAL)
    finally:
        b.close()
        a.close()


class CloudSync:
    def __init__(self, repo: str, token: str, data_dir: str, out_dir: str, interval: float = 240.0):
        from huggingface_hub import HfApi
        self.repo, self.token, self.data_dir, self.out_dir, self.interval = repo, token, data_dir, out_dir, interval
        self.api = HfApi(token=token)
        self._sig = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    # ---------- restore (before the service starts) ----------
    def restore(self) -> bool:
        from huggingface_hub import snapshot_download
        tmp = tempfile.mkdtemp(prefix="restore_")
        try:
            snapshot_download(self.repo, repo_type="dataset", token=self.token, local_dir=tmp)
        except Exception as e:  # noqa: BLE001
            print(f"[sync] nothing to restore ({e.__class__.__name__})")
            return False
        n = 0
        for sub, dest in (("data", self.data_dir), ("out", self.out_dir)):
            root = os.path.join(tmp, sub)
            for base, _, names in os.walk(root):
                for f in names:
                    s = os.path.join(base, f)
                    d = os.path.join(dest, os.path.relpath(s, root))
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.copy2(s, d)
                    n += 1
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"[sync] restored {n} files from {self.repo}")
        return n > 0

    # ---------- backup ----------
    def _stage(self, stage: str) -> dict:
        sig = {}
        d, o = self.data_dir, self.out_dir
        for rel in ("accounts.db",):
            if os.path.isfile(os.path.join(d, rel)):
                _sqlite_copy(os.path.join(d, rel), os.path.join(stage, "data", rel))
        if os.path.isfile(os.path.join(o, "events.db")):
            _sqlite_copy(os.path.join(o, "events.db"), os.path.join(stage, "out", "events.db"))
        for sub, src_root, keep in (("data/baselines", os.path.join(d, "baselines"), 1000), ("out/snapshots", os.path.join(o, "snapshots"), KEEP_SNAPSHOTS),
                                    ("out/reports", os.path.join(o, "reports"), KEEP_REPORTS)):
            if os.path.isdir(src_root):
                files = sorted((f for f in os.listdir(src_root) if os.path.isfile(os.path.join(src_root, f)) and not f.endswith((".tmp", "_trail.jpg"))),
                               key=lambda f: os.path.getmtime(os.path.join(src_root, f)))[-keep:]
                for f in files:
                    os.makedirs(os.path.join(stage, sub), exist_ok=True)
                    shutil.copy2(os.path.join(src_root, f), os.path.join(stage, sub, f))
        for f in os.listdir(d) if os.path.isdir(d) else []:
            if f.startswith("zones") and os.path.isfile(os.path.join(d, f)):
                os.makedirs(os.path.join(stage, "data"), exist_ok=True)
                shutil.copy2(os.path.join(d, f), os.path.join(stage, "data", f))
        for base, _, names in os.walk(stage):                           # signature of what would be uploaded
            for f in names:
                p = os.path.join(base, f)
                h = hashlib.sha1()
                with open(p, "rb") as fh:
                    h.update(fh.read() if os.path.getsize(p) < 8_000_000 else str(os.path.getsize(p)).encode())
                sig[os.path.relpath(p, stage)] = h.hexdigest()
        return sig

    def backup(self, force: bool = False) -> bool:
        with self._lock:
            stage = tempfile.mkdtemp(prefix="backup_")
            try:
                sig = self._stage(stage)
                if not sig or (sig == self._sig and not force):
                    return False
                self.api.upload_folder(folder_path=stage, repo_id=self.repo, repo_type="dataset",
                                       commit_message="backup", delete_patterns=["out/snapshots/*", "out/reports/*"])
                self._sig = sig
                print(f"[sync] backed up {len(sig)} files to {self.repo}")
                return True
            except Exception as e:  # noqa: BLE001
                print(f"[sync] backup failed: {e.__class__.__name__}: {str(e)[:160]}")
                return False
            finally:
                shutil.rmtree(stage, ignore_errors=True)

    def start(self):
        def loop():
            while not self._stop.wait(self.interval):
                self.backup()
        threading.Thread(target=loop, daemon=True, name="cloud-sync").start()

    def stop(self):
        self._stop.set()
        self.backup(force=True)


def from_env(data_dir: str, out_dir: str):
    repo, token = os.environ.get("PERSIST_REPO"), os.environ.get("HF_TOKEN")
    if not (repo and token):
        return None
    try:
        return CloudSync(repo, token, data_dir, out_dir)
    except Exception as e:  # noqa: BLE001
        print(f"[sync] disabled ({e.__class__.__name__})")
        return None
