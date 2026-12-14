# Run Intruder Guard in the cloud for free (Oracle Cloud "Always Free")

Nothing has to run on your laptop afterwards. The VM keeps the service running 24/7, restarts it if it crashes or the VM
reboots, and stores accounts, learned normals, alert history and footage on its own disk.

## What you do (about 15 minutes)
1. **Sign up** at <https://www.oracle.com/cloud/free/>. A card is needed only to verify identity; the Always Free resources
   are never charged. Pick a home region near you (it cannot be changed later).
2. **Create the VM**: Menu -> Compute -> Instances -> *Create instance*
   * Image: **Canonical Ubuntu 24.04** (Ampere / aarch64 is fine)
   * Shape: *Change shape* -> Ampere -> **VM.Standard.A1.Flex**, **4 OCPU, 24 GB** (shows "Always Free-eligible")
   * Networking: keep "Assign a public IPv4 address"
   * SSH keys: *Paste public keys* and paste your public key (`~/.ssh/id_ed25519.pub`)
   * Boot volume: 100 GB is within the free allowance
   * If it says *Out of host capacity*, try another availability domain or retry later (free ARM capacity is popular).
3. **Open the web ports**: Instance -> Subnet -> Default security list -> *Add ingress rules*:
   source CIDR `0.0.0.0/0`, TCP, destination ports `80,443`.
4. Send me the VM's **public IP**. I connect over SSH from your laptop and run the setup for you
   (or do it yourself: `scp .env ubuntu@IP:~/intruder.env`, then `scp deploy/oracle_setup.sh ubuntu@IP:` and `ssh ubuntu@IP bash oracle_setup.sh`).

## What the setup does
Installs Python, ffmpeg and Caddy; clones this repo to `/opt/intruder-guard`; installs the dependencies (CPU PyTorch);
creates a `systemd` service `intruder-guard`; serves it over HTTPS at `https://<ip-with-dashes>.sslip.io` with a real
certificate; copies your keys from `.env` (Groq, OpenRouter, Telegram) and locks the first account to your owner email.

## Day to day
| Task | Command (on the VM) |
|---|---|
| Update to the latest code | `bash /opt/intruder-guard/deploy/update.sh` |
| See the log | `sudo journalctl -u intruder-guard -f` |
| Restart | `sudo systemctl restart intruder-guard` |
| Change a key | `nano /opt/intruder-guard/.env` then restart |
| Where the data is | `/var/lib/intruder-guard/{data,out}` (accounts, learned normals, events, clips, reports) |

The link only changes if the VM's public IP changes (it stays while the VM exists). After a change run
`python tools/publish_backend.py <new link> --push` so installed apps follow.
