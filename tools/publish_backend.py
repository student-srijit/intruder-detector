"""Point the phone app at the live service. The app reads backend.json from this repo (raw GitHub), so a new tunnel
link never needs a new app.   python tools/publish_backend.py https://xxxx.trycloudflare.com [--push]"""
import json
import subprocess
import sys
import time

if len(sys.argv) < 2:
    sys.exit(__doc__)
url = sys.argv[1].rstrip("/")
json.dump({"url": url, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, open("backend.json", "w"))
subprocess.run(["git", "add", "backend.json"], check=True)
subprocess.run(["git", "commit", "-m", "Update live backend link", "--", "backend.json"], check=True)
if "--push" in sys.argv:
    subprocess.run(["git", "push", "origin", "main"], check=True)
    print("published:", url)
