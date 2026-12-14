#!/usr/bin/env bash
# Intruder Guard: one-shot setup for any Ubuntu VM (Azure for Students, Oracle Always Free, ...; ARM or x86).
#   1. (optional) from your laptop:  scp .env <user>@<VM-IP>:~/intruder.env      <- your Groq / OpenRouter / Telegram keys
#   2. on the VM:                    bash vm_setup.sh
# Installs the service (auto-starts at boot, restarts if it crashes), HTTPS with a real certificate on
# https://<ip-with-dashes>.sslip.io (no domain or account needed), and keeps all state on the VM's disk.
set -euo pipefail
REPO="https://github.com/student-srijit/intruder-detector"
APP=/opt/intruder-guard
STATE=/var/lib/intruder-guard
say() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
if [ "$(id -u)" -eq 0 ]; then echo "Run this as the normal user of the VM (azureuser / ubuntu), not root."; exit 1; fi

say "1/7 packages"
APT="sudo apt-get -o DPkg::Lock::Timeout=600"      # a fresh VM is still running its own updates: wait for the apt lock
$APT update -y
sudo DEBIAN_FRONTEND=noninteractive $APT install -y python3 python3-venv python3-pip git ffmpeg curl gpg \
    libgl1 libglib2.0-0 debian-keyring debian-archive-keyring apt-transport-https
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  $APT update -y
  sudo DEBIAN_FRONTEND=noninteractive $APT install -y caddy
fi

say "2/7 firewall on the VM (ports 80 and 443)"
if command -v iptables >/dev/null; then              # Oracle images block them by default; Azure images do not
  for p in 80 443; do
    sudo iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 1 -p tcp --dport "$p" -j ACCEPT
  done
  if [ -d /etc/iptables ]; then sudo sh -c 'iptables-save > /etc/iptables/rules.v4'; fi
fi

say "3/7 code"
sudo mkdir -p "$APP" "$STATE/data" "$STATE/out" "$STATE/ultralytics"
sudo chown -R "$USER":"$USER" "$APP" "$STATE"
if [ -d "$APP/.git" ]; then git -C "$APP" pull --ff-only; else git clone --depth 1 "$REPO" "$APP"; fi

say "4/7 python environment (the first install downloads ~1 GB, a few minutes)"
python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q -U pip
"$APP/venv/bin/pip" install -q torch torchvision --index-url https://download.pytorch.org/whl/cpu \
  || "$APP/venv/bin/pip" install -q torch torchvision      # fallback: the default PyPI build
"$APP/venv/bin/pip" install -q -r "$APP/requirements-cloud.txt"
(cd "$APP" && "$APP/venv/bin/python" -c "from ultralytics import YOLO; YOLO('yolov8n.pt')" >/dev/null 2>&1) || true

say "5/7 settings"
touch "$APP/.env"
if [ -f "$HOME/intruder.env" ]; then cp "$HOME/intruder.env" "$APP/.env"; fi
sed -i 's/\r$//' "$APP/.env"                       # a .env copied from Windows has CRLF line endings
[ -n "$(tail -c1 "$APP/.env")" ] && echo >> "$APP/.env"
if ! grep -q '^OWNER_EMAIL=' "$APP/.env"; then
  read -r -p "Owner email (ONLY this address can create the first, owner account): " OE
  echo "OWNER_EMAIL=$OE" >> "$APP/.env"
fi
grep -q '^PAIR_KEY=' "$APP/.env" || echo "PAIR_KEY=$(python3 -c 'import secrets;print(secrets.token_hex(3))')" >> "$APP/.env"
chmod 600 "$APP/.env"
grep -q '^GROQ_API_KEY=' "$APP/.env" || echo "note: no GROQ_API_KEY in .env: AI checks stay off until you add one (nano $APP/.env, then: sudo systemctl restart intruder-guard)"

say "6/7 service"
IMGSZ=0; [ "$(nproc)" -le 2 ] && IMGSZ=480           # a small 2-core VM: faster detector input size
sudo tee /etc/systemd/system/intruder-guard.service >/dev/null <<UNIT
[Unit]
Description=Intruder Guard
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$APP
Environment=PORT=7860 INTRUDER_PUBLIC=1 PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 YOLO_CONFIG_DIR=$STATE/ultralytics
ExecStart=$APP/venv/bin/python -u demo.py --public --login --no-browser --keep --target-fps 8 --max-cameras 8 --imgsz $IMGSZ --out $STATE/out --data-dir $STATE/data
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable --now intruder-guard

say "7/7 https"
IP="$(curl -fsS https://api.ipify.org)"
DOMAIN="${IP//./-}.sslip.io"
sudo tee /etc/caddy/Caddyfile >/dev/null <<CADDY
$DOMAIN {
    reverse_proxy 127.0.0.1:7860 {
        flush_interval -1
    }
}
CADDY
sudo systemctl enable caddy
sudo systemctl restart caddy

printf 'waiting for the service'
for _ in $(seq 1 60); do
  if curl -fs http://127.0.0.1:7860/api/info >/dev/null; then break; fi
  printf '.'; sleep 2
done
echo
if curl -fs http://127.0.0.1:7860/api/info >/dev/null; then
  printf '\n\033[1;32mIntruder Guard is running.\033[0m\n   Link:  https://%s\n   (the https certificate takes up to a minute the first time; if the link does not open, check that ports 80 and 443 are open in the Oracle security list)\n' "$DOMAIN"
else
  echo "The service did not start. Look at:  sudo journalctl -u intruder-guard -n 60 --no-pager"
  exit 1
fi
