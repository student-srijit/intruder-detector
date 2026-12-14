#!/usr/bin/env bash
# Update the running service to the latest code on GitHub (run on the VM): bash /opt/intruder-guard/deploy/update.sh
set -euo pipefail
APP=/opt/intruder-guard
git -C "$APP" pull --ff-only
"$APP/venv/bin/pip" install -q -r "$APP/requirements-cloud.txt"
sudo systemctl restart intruder-guard
echo "updated and restarted"
