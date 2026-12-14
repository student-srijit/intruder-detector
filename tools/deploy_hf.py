"""Deploy the whole service to a free Hugging Face Space so nothing has to run on your laptop.

    python tools/deploy_hf.py --dry-run             # list what would be uploaded
    python tools/deploy_hf.py                       # uses your cached `huggingface-cli login` (or HF_TOKEN)

What it does (all free tier):
  1. creates a PRIVATE dataset repo <you>/intruder-guard-data and, the first time only, seeds it with your local
     accounts / learned normals so the same sign-in works in the cloud (it is the service's persistent storage);
  2. creates a Gradio-type Space <you>/intruder-guard (these are free; Docker Spaces need PRO) whose app.py starts our
     own server, and uploads an allow-list of files (never .env, notebooks, android sources, local data);
  3. stores GROQ_API_KEY, OPENROUTER_API_KEY, TELEGRAM_*, HF_TOKEN (for the backup) and a random PAIR_KEY as Space
     *secrets* (hidden from visitors) and locks the first account to your owner email (OWNER_EMAIL).
Secrets are never printed. Re-running updates the code and keeps the cloud data.
"""
import argparse
import os
import secrets
import sqlite3
import sys
import tempfile

from huggingface_hub import CommitOperationAdd, HfApi, get_token

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, ROOT)
FRONT = """---
title: Intruder Guard
emoji: 🛡️
colorFrom: red
colorTo: gray
sdk: gradio
sdk_version: 4.44.1
python_version: "3.11"
app_file: app.py
pinned: false
---

"""
REQS = """--extra-index-url https://download.pytorch.org/whl/cpu
torch
torchvision
ultralytics>=8.3
opencv-python-headless
numpy
pyyaml
requests
groq
fpdf2
imageio-ffmpeg
huggingface_hub
"""
SECRET_KEYS = ("GROQ_API_KEY", "OPENROUTER_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
FILES = ["app.py", "demo.py", "config.yaml", "yolov8n.pt"]
WEB = ["index.html", "IntruderGuard.apk"]


def read_env(path):
    out = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


def local_owner_email():
    p = os.path.join(ROOT, "data", "accounts.db")
    if not os.path.isfile(p):
        return ""
    try:
        row = sqlite3.connect(p).execute("SELECT email FROM users WHERE role='owner' ORDER BY id LIMIT 1").fetchone()
        return row[0] if row else ""
    except sqlite3.Error:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", help="owner/name (default: <your username>/intruder-guard)")
    ap.add_argument("--no-secrets", action="store_true", help="do not copy keys from .env to the Space")
    ap.add_argument("--no-seed", action="store_true", help="do not copy local accounts/learned normals to the cloud data repo")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    for f in FILES:
        if not os.path.isfile(os.path.join(ROOT, f)):
            sys.exit(f"missing {f}")
    with tempfile.TemporaryDirectory() as tmp:
        open(os.path.join(tmp, "README.md"), "w", encoding="utf-8").write(FRONT + open(os.path.join(ROOT, "README.md"), encoding="utf-8").read())
        open(os.path.join(tmp, "requirements.txt"), "w", encoding="utf-8").write(REQS)
        files = [(os.path.join(ROOT, f), f) for f in FILES] + [(os.path.join(ROOT, "web", f), "web/" + f) for f in WEB]
        for n in sorted(os.listdir(os.path.join(ROOT, "intruder"))):
            if n.endswith(".py"):
                files.append((os.path.join(ROOT, "intruder", n), "intruder/" + n))
        files += [(os.path.join(tmp, "README.md"), "README.md"), (os.path.join(tmp, "requirements.txt"), "requirements.txt")]
        print(f"{len(files)} files, {sum(os.path.getsize(p) for p, _ in files) / 1e6:.0f} MB")
        if a.dry_run:
            for _, rel in files:
                print("  ", rel)
            return

        api = HfApi()
        me = api.whoami()["name"]
        repo = a.space or f"{me}/intruder-guard"
        data_repo = f"{me}/intruder-guard-data"

        api.create_repo(data_repo, repo_type="dataset", private=True, exist_ok=True)
        seeded = "data/accounts.db" in api.list_repo_files(data_repo, repo_type="dataset")
        if not a.no_seed and not seeded:
            from intruder.cloudsync import CloudSync
            empty_out = os.path.join(tmp, "no_out")
            os.makedirs(empty_out)
            CloudSync(data_repo, get_token(), os.path.join(ROOT, "data"), empty_out).backup(force=True)
            print("seeded the private data repo with your local accounts and learned normals")
        print(f"cloud data repo: {data_repo} (private), already had data: {seeded}")

        print(f"deploying Space {repo} as {me} ...")
        api.create_repo(repo, repo_type="space", space_sdk="gradio", exist_ok=True)
        api.create_commit(repo, repo_type="space", commit_message="Deploy Intruder Guard",
                          operations=[CommitOperationAdd(path_in_repo=rel, path_or_fileobj=p) for p, rel in files])

        if not a.no_secrets:
            env = read_env(os.path.join(ROOT, ".env"))
            sec = {k: env[k] for k in SECRET_KEYS if env.get(k)}
            sec["HF_TOKEN"] = get_token()
            sec["PAIR_KEY"] = secrets.token_hex(3)
            owner = local_owner_email()
            if owner:
                sec["OWNER_EMAIL"] = owner
            for k, v in sec.items():
                api.add_space_secret(repo, k, v)
            api.add_space_variable(repo, "PERSIST_REPO", data_repo)
            if env.get("GROQ_VISION_MODEL"):
                api.add_space_variable(repo, "GROQ_VISION_MODEL", env["GROQ_VISION_MODEL"])
            print("secrets set:", ", ".join(sorted(sec)))
        url = "https://" + repo.replace("/", "-").replace("_", "-").lower() + ".hf.space"
        print(f"\nBuilding now (first build ~5-10 min).  Space page: https://huggingface.co/spaces/{repo}")
        print(f"Public link: {url}")


if __name__ == "__main__":
    main()
