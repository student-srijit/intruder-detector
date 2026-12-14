# Run Intruder Guard in the cloud with Azure for Students (no credit card)

Nothing has to run on your laptop afterwards. The VM runs the service 24/7, restarts it after a crash or reboot, and keeps
accounts, learned normals, alert history and footage on its own disk. (Prefer Oracle's free-forever VM? See [ORACLE.md](ORACLE.md).)

> **Credit, not free forever.** Azure for Students gives $100 of credit with no card; when it runs out the subscription is
> disabled until you upgrade. A small VM lasts months on it, which is plenty for a hackathon and a demo period.

## What you do (about 15 minutes)
1. **Sign up** at <https://azure.microsoft.com/free/students/> with your college email and verify it. No card is asked.
2. **Create the VM**: portal.azure.com -> *Virtual machines* -> *Create* -> *Azure virtual machine*
   * Subscription: **Azure for Students**; Resource group: *Create new* (`intruder-guard`)
   * Region: one the portal accepts (student subscriptions can only use some regions); a region near you is best
   * Image: **Ubuntu Server 24.04 LTS** (x64 Gen2 is fine)
   * Size: *See all sizes* -> a **2 vCPU / 4 GiB** one such as **B2s** or **B2as_v2** (check the price per hour in the list:
     keep it around $0.05/hour or less so the credit lasts months). Do not choose a 1 GiB size: the detector needs more memory.
   * Authentication: **SSH public key**, username `azureuser`, *Use existing public key*, paste your public key
     (`~/.ssh/id_ed25519.pub`)
   * Inbound ports: allow **SSH (22), HTTP (80) and HTTPS (443)**
   * Disks: the default 30 GB Standard SSD is enough
   * Networking tab -> Public IP -> *Create new* -> SKU **Standard** (it is static), so the https link never changes
   * Management tab: make sure **auto-shutdown is off**
   * *Review + create* -> *Create*
3. Send me the VM's **public IP** (VM -> Overview) and the username. I connect over SSH from your laptop and run the setup
   (or do it yourself: `scp .env azureuser@IP:~/intruder.env`, `scp deploy/vm_setup.sh azureuser@IP:`, then `ssh azureuser@IP bash vm_setup.sh`).
4. Optional: *Cost Management -> Budgets* to watch the remaining credit. Stopping the VM from the portal ("Deallocate")
   pauses the cost; the static IP keeps the same link when you start it again.

## What the setup does
Installs Python, ffmpeg and Caddy; clones this repo to `/opt/intruder-guard`; installs the dependencies (CPU PyTorch);
creates a `systemd` service `intruder-guard`; serves it over HTTPS at `https://<ip-with-dashes>.sslip.io` with a real
certificate; copies your keys from `.env` (Groq, OpenRouter, Telegram) and locks the first account to your owner email.
On a 2-core VM the detector runs at a smaller input size (480) so it stays responsive: expect roughly 3-4 fps per camera.

## Day to day
| Task | Command (on the VM) |
|---|---|
| Update to the latest code | `bash /opt/intruder-guard/deploy/update.sh` |
| See the log | `sudo journalctl -u intruder-guard -f` |
| Restart | `sudo systemctl restart intruder-guard` |
| Change a key | `nano /opt/intruder-guard/.env` then restart |
| Where the data is | `/var/lib/intruder-guard/{data,out}` |

If the public IP ever changes, run `python tools/publish_backend.py <new link> --push` so installed apps follow.
