"""Deploy the judge console to a free Hugging Face Space (Docker, CPU) so it runs without your laptop.

    python tools/deploy_hf.py                       # uses your cached `huggingface-cli login` (or HF_TOKEN)
    python tools/deploy_hf.py --space myname/intruder-guard --no-secrets

Uploads ONLY an allow-list of files (never .env, notebooks, android sources), then stores GROQ_API_KEY /
TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID from your local .env as Space *secrets* (hidden from visitors), plus a random
ADMIN_KEY (host login) that is printed once on this terminal.
"""
import argparse
import os
import secrets
import sys
import tempfile

from huggingface_hub import HfApi

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
FRONT = """---
title: Intruder Guard
emoji: 🛡️
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

"""
SECRET_KEYS = ("GROQ_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
FILES = ["Dockerfile", "requirements-cloud.txt", "demo.py", "config.yaml", "yolov8n.pt"]
DIRS = ["intruder", "web", "demo_clips"]


def read_env(path):
    out = {}
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", help="owner/name (default: <your username>/intruder-guard)")
    ap.add_argument("--no-secrets", action="store_true", help="do not copy keys from .env to the Space")
    ap.add_argument("--dry-run", action="store_true", help="list what would be uploaded and exit")
    a = ap.parse_args()

    for f in FILES:
        if not os.path.isfile(os.path.join(ROOT, f)):
            sys.exit(f"missing {f}" + ("  (run the demo once so ultralytics downloads it)" if f.endswith(".pt") else ""))

    with tempfile.TemporaryDirectory() as tmp:
        readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
        open(os.path.join(tmp, "README.md"), "w", encoding="utf-8").write(FRONT + readme)

        def allow_files():
            for d in DIRS:
                for base, dirs, names in os.walk(os.path.join(ROOT, d)):
                    dirs[:] = [x for x in dirs if x != "__pycache__"]
                    for n in names:
                        if n.endswith((".pyc", ".md")) and d == "demo_clips":
                            continue
                        yield os.path.join(base, n), os.path.relpath(os.path.join(base, n), ROOT).replace("\\", "/")
            for f in FILES:
                yield os.path.join(ROOT, f), f
            yield os.path.join(tmp, "README.md"), "README.md"

        files = list(allow_files())
        total = sum(os.path.getsize(p) for p, _ in files) / 1e6
        print(f"{len(files)} files, {total:.0f} MB")
        if a.dry_run:
            for _, rel in files:
                print("  ", rel)
            return

        api = HfApi()
        me = api.whoami()["name"]
        repo = a.space or f"{me}/intruder-guard"
        print(f"deploying to Space {repo} as {me} ...")
        api.create_repo(repo, repo_type="space", space_sdk="docker", exist_ok=True)

        # one commit for everything
        from huggingface_hub import CommitOperationAdd
        ops = [CommitOperationAdd(path_in_repo=rel, path_or_fileobj=p) for p, rel in files]
        api.create_commit(repo, repo_type="space", operations=ops, commit_message="Deploy Intruder Guard console")

        if not a.no_secrets:
            env = read_env(os.path.join(ROOT, ".env"))
            admin = env.get("ADMIN_KEY") or secrets.token_urlsafe(9)
            sec = {k: env[k] for k in SECRET_KEYS if env.get(k)}
            sec["ADMIN_KEY"] = admin
            sec["PAIR_KEY"] = env.get("PAIR_KEY") or secrets.token_hex(3)
            if env.get("GROQ_VISION_MODEL"):
                api.add_space_variable(repo, "GROQ_VISION_MODEL", env["GROQ_VISION_MODEL"])
            for k, v in sec.items():
                api.add_space_secret(repo, k, v)
            print("secrets set:", ", ".join(sec))
            print(f"\nHOST KEY (use 'Host login' on the page; keep it private): {admin}")
        url = "https://" + repo.replace("/", "-").replace("_", "-").lower() + ".hf.space"
        print(f"\nBuilding now (first build takes ~5-10 min).  Space page: https://huggingface.co/spaces/{repo}")
        print(f"Public link for judges: {url}")


if __name__ == "__main__":
    main()
