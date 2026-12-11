# Deploying to a VPS

This guide takes a fresh Ubuntu 24.04 VPS to a running bot that restarts on its own after
crashes and reboots. Commands marked **(PC)** run on your computer. Everything else runs
on the server.

Any small x86-64 VPS works; the bot needs well under 256 MB of RAM. The examples use
OVHcloud's VPS-1, whose default user is `ubuntu`.

## 1. Create an SSH key (PC)

Skip this if you already have `~/.ssh/id_ed25519.pub`. Windows PowerShell, macOS and Linux
all ship OpenSSH:

```bash
ssh-keygen -t ed25519 -C "market-alert-bot"
cat ~/.ssh/id_ed25519.pub        # PowerShell: type $env:USERPROFILE\.ssh\id_ed25519.pub
```

When ordering the VPS, choose **Ubuntu 24.04** and paste this public key. Then connect:

```bash
ssh ubuntu@<SERVER_IP>
```

## 2. Basic hardening

```bash
sudo apt update && sudo apt upgrade -y

# Firewall: only SSH in. The bot needs no open ports.
sudo ufw allow OpenSSH
sudo ufw enable

# Key-only SSH, no root login. The file name starts with 00- on purpose: sshd keeps
# the FIRST value it reads for each option, and images often ship a
# 50-cloud-init.conf that sets "PasswordAuthentication yes".
printf "PasswordAuthentication no\nKbdInteractiveAuthentication no\nPermitRootLogin no\n" \
  | sudo tee /etc/ssh/sshd_config.d/00-hardening.conf
sudo sshd -t && sudo systemctl reload ssh
sudo sshd -T | grep -E "^(passwordauthentication|kbdinteractiveauthentication|permitrootlogin) "
# expected: all three set to "no"
```

> Before closing your session, open a **second** terminal and check that
> `ssh ubuntu@<SERVER_IP>` still works. If it doesn't, you can still undo the change
> from the first terminal.

Ubuntu installs security updates automatically (`unattended-upgrades`). Optionally, let it
reboot at night when a kernel update needs it. The bot comes back by itself:

```bash
echo 'Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";' \
  | sudo tee /etc/apt/apt.conf.d/52auto-reboot
```

## 3. Install Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
exit                              # log out and back in so the group change applies
```

Check it with `docker run --rm hello-world`.

## 4. Get the code and the secrets

```bash
git clone https://github.com/Ramdo7/market-alert-bot.git
cd market-alert-bot
```

Copy your working `.env` from your computer **(PC)**, from the project folder:

```bash
scp .env ubuntu@<SERVER_IP>:~/market-alert-bot/.env
```

Then lock it down on the server:

```bash
chmod 600 .env
```

## 5. Start the bot

> **Stop the bot on your computer first.** Two copies would send every alert twice.

```bash
docker compose up -d --build
docker compose ps                 # STATUS should become "healthy" after a few minutes
docker compose logs -f            # Ctrl+C stops following, not the bot
```

Then check it from inside the container:

```bash
docker compose exec bot python -m marketbot check-sources
docker compose exec bot python -m marketbot test-telegram
```

The first cycle on a new server is a warm-up: it stores the current news without alerting.

## Day-to-day operations

| Task | Command |
|---|---|
| Follow logs | `docker compose logs -f --tail 100` |
| Status / health | `docker compose ps` |
| Deploy a new version | `git pull && docker compose up -d --build` |
| Change a setting in `.env` | edit it, then `docker compose up -d` |
| Change `config/sources.yaml` | edit it, then `docker compose restart` |
| Stop / start | `docker compose stop` / `docker compose start` |
| Back up the database | `docker compose cp bot:/app/data/marketbot.db ./backup.db` |
| Free disk from old images | `docker image prune -f` |

The database only holds dedup memory, recent alerts and daily stats. Losing it costs
nothing more than a warm-up cycle.

## How it stays up

- `restart: unless-stopped` restarts the container after a crash, and the Docker service
  starts it again after a reboot.
- The loop catches errors per source and per cycle, so a broken feed or a failed API call
  never stops the process.
- The image `HEALTHCHECK` marks the container unhealthy if no cycle has finished in the
  last 15 minutes. This shows in `docker compose ps`.
- The bot reports on Telegram when a source has been down for an hour, when the daily LLM
  budget is hit, and once a day with a summary.
- Docker log rotation caps logs at about 30 MB.

## Troubleshooting

- **Truth Social fails only on the server.** Cloudflare often blocks datacenter IPs. The
  trumpstruth.org mirror still covers Trump's posts. To stop the daily warnings, set
  `enabled: false` on the Truth Social source and run `docker compose restart`.
- **`unhealthy`.** Look at `docker compose logs --tail 200` for repeated tracebacks. A bad
  `.env` value makes the bot exit at start-up with a `Configuration error` line.
- **No alerts for days.** That is usually the filter working. Set `LOG_LEVEL=DEBUG` in
  `.env` and run `docker compose up -d` to see every score and the model's reasoning.
