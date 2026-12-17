"""Run Intruder Guard from this computer, hands-free.

    python tools/run_service.py                 # server + public https link + watchdog (what the autostart task runs)
    python tools/run_service.py --no-publish    # do not update backend.json on GitHub
    python tools/run_service.py --no-tunnel     # local only

It starts the web service and a free Cloudflare tunnel, restarts either one if it dies or stops answering, keeps the
computer awake while it runs, publishes every new public link to backend.json on GitHub (so installed apps find the
service by themselves) and sends the link to your Telegram. Logs: logs/service.log and logs/server.log.
Install it to start at login:  powershell -ExecutionPolicy Bypass -File tools/install_autostart.ps1
"""
import argparse
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LOGS = os.path.join(ROOT, "logs")
BIN = os.path.join(ROOT, "tools", "bin")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CF_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


def log(msg: str):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001  (pythonw has no console)
        pass
    try:
        with open(os.path.join(LOGS, "service.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def read_env() -> dict:
    out = {}
    p = os.path.join(ROOT, ".env")
    if os.path.isfile(p):
        for line in open(p, encoding="utf-8", errors="ignore"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


def probe(url: str, timeout: float = 8.0) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/api/info", timeout=timeout) as r:
            return json.loads(r.read()).get("app") == "intruder-guard"
    except Exception:  # noqa: BLE001
        return False


def internet_ok() -> bool:
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=5).close()
        return True
    except OSError:
        return False


def find_cloudflared() -> str:
    exe = os.path.join(BIN, "cloudflared.exe" if os.name == "nt" else "cloudflared")
    if os.path.isfile(exe):
        return exe
    found = shutil.which("cloudflared")
    if found:
        return found
    if os.name != "nt":
        sys.exit("cloudflared not found: install it from https://github.com/cloudflare/cloudflared/releases")
    log("downloading cloudflared (once) ...")
    os.makedirs(BIN, exist_ok=True)
    urllib.request.urlretrieve(CF_URL, exe + ".part")
    os.replace(exe + ".part", exe)
    return exe


def find_gh() -> str | None:
    for c in (shutil.which("gh"), r"C:\Program Files\GitHub CLI\gh.exe"):
        if c and os.path.isfile(c):
            return c
    return None


def repo_slug() -> str:
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        return re.sub(r"^.*github\.com[:/]", "", url).removesuffix(".git")
    except Exception:  # noqa: BLE001
        return "student-srijit/intruder-detector"


def publish(url: str) -> bool:
    """Write backend.json on GitHub through the API (does not touch your local git state)."""
    gh = find_gh()
    if not gh:
        log("publish skipped: GitHub CLI (gh) not found")
        return False
    slug = repo_slug()
    body = json.dumps({"url": url, "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    try:
        sha = subprocess.run([gh, "api", f"repos/{slug}/contents/backend.json", "--jq", ".sha"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        cmd = [gh, "api", "--method", "PUT", f"repos/{slug}/contents/backend.json", "-f", "message=Update live backend link",
               "-f", "content=" + base64.b64encode(body.encode()).decode(), "-f", "branch=main"]
        if sha:
            cmd += ["-f", "sha=" + sha]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45, creationflags=NO_WINDOW)
        if r.returncode == 0:
            log(f"published the link to {slug}/backend.json")
            return True
        log(f"publish failed: {r.stderr.strip()[:200]}")
    except Exception as e:  # noqa: BLE001
        log(f"publish failed: {e.__class__.__name__}")
    return False


def telegram(text: str):
    env = read_env()
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data=data, timeout=15).read()
    except Exception as e:  # noqa: BLE001
        log(f"telegram notice failed: {e.__class__.__name__}")


class Service:
    def __init__(self, a):
        self.a = a
        self.server = self.tunnel = None
        self.url = ""                  # current public link (when the tunnel is up)
        self.published = ""            # last link written to GitHub
        self.last_publish_try = 0.0
        self.local_fails = self.public_fails = 0
        self.t_local = self.t_public = 0.0
        self.server_started = 0.0
        self.tunnel_started = 0.0

    # ---------- processes ----------
    def start_server(self):
        env = dict(os.environ, PORT=str(self.a.port), INTRUDER_PUBLIC="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        logf = open(os.path.join(LOGS, "server.log"), "a", encoding="utf-8")
        cmd = [sys.executable.replace("pythonw.exe", "python.exe"), "-u", "demo.py", "--public", "--login", "--no-browser", "--keep",
               "--target-fps", "8", "--max-cameras", "8", "--out", "demo_out_public"]
        self.server = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=logf, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.server_started = time.time()
        self.local_fails = 0
        log(f"server started (pid {self.server.pid})")

    def start_tunnel(self):
        self.url, self.public_fails = "", 0
        self.tunnel_started = time.time()
        exe = find_cloudflared()
        self.tunnel = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", f"http://127.0.0.1:{self.a.port}"],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="ignore",
                                       creationflags=NO_WINDOW)
        log(f"tunnel started (pid {self.tunnel.pid})")
        proc = self.tunnel

        def reader():
            for line in proc.stdout:
                m = URL_RE.search(line)
                if m and proc is self.tunnel and not self.url:
                    self.url = m.group(0)
                    log(f"public link: {self.url}")
        threading.Thread(target=reader, daemon=True).start()

    @staticmethod
    def stop(proc):
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()

    # ---------- watchdog ----------
    def tick(self):
        now = time.time()
        if self.server.poll() is not None:
            log(f"server exited ({self.server.returncode}); restarting")
            time.sleep(2)
            self.start_server()
        elif now - self.t_local > 20 and now - self.server_started > 180:
            self.t_local = now
            self.local_fails = 0 if probe(f"http://127.0.0.1:{self.a.port}") else self.local_fails + 1
            if self.local_fails >= 3:
                log("server stopped answering; restarting it")
                self.stop(self.server)
                self.start_server()
        if self.a.no_tunnel:
            return
        if self.tunnel.poll() is not None:
            log(f"tunnel exited ({self.tunnel.returncode}); restarting")
            time.sleep(3)
            self.start_tunnel()
            return
        if self.url and now - self.t_public > 30:
            self.t_public = now
            ok = probe(self.url)
            self.public_fails = 0 if ok else self.public_fails + 1
            if ok and self.url != self.published:
                self.on_new_link()
            elif self.public_fails >= 4 and now - self.tunnel_started > 240 and internet_ok():   # slow back-off: Cloudflare rate-limits new quick tunnels
                log("public link stopped answering; opening a new tunnel")
                self.stop(self.tunnel)
                self.start_tunnel()

    def on_new_link(self):
        if time.time() - self.last_publish_try < 60:
            return
        self.last_publish_try = time.time()
        if self.a.no_publish or publish(self.url):
            self.published = self.url
            telegram(f"Intruder Guard is online. Link: {self.url}")

    def run(self):
        os.makedirs(LOGS, exist_ok=True)
        for f in ("service.log", "server.log"):
            p = os.path.join(LOGS, f)
            if os.path.isfile(p) and os.path.getsize(p) > 5_000_000:
                os.replace(p, p + ".old")
        guard = socket.socket()
        try:
            guard.bind(("127.0.0.1", 47831))          # one supervisor at a time
        except OSError:
            sys.exit("already running")
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)   # ES_CONTINUOUS | ES_SYSTEM_REQUIRED: no sleep while running
        log("=== supervisor started ===")
        self.start_server()
        if not self.a.no_tunnel:
            self.start_tunnel()
        try:
            while True:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001
                    log(f"watchdog error: {e.__class__.__name__}: {e}")
                time.sleep(5)
        except KeyboardInterrupt:
            pass
        finally:
            log("stopping")
            self.stop(self.tunnel)
            self.stop(self.server)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7860)
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--no-tunnel", action="store_true")
    Service(ap.parse_args()).run()


if __name__ == "__main__":
    main()
