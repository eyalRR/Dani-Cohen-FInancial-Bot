# Cloud Deployment Plan (Oracle Cloud VM + Docker)

This guide covers deploying **Dani Cohen Financial Bot** to the Oracle Cloud Ubuntu VM using Docker Compose and `cron`.

## Verified Target Environment

- **Host:** Oracle Cloud VM (`158.178.131.241`, user `ubuntu`)
- **OS:** Ubuntu `20.04.6 LTS` (`x86_64`), host timezone `Etc/UTC`
- **Resources:** 2 vCPU, ~952 MiB RAM, 2.0 GiB Swap, ~36 GiB free disk
- **Pre-installed tools:** `docker` (`28.1.1`), `docker compose` (`v2.35.1`), `git` (`2.25.1`), user `ubuntu` already in `docker` group
- **Co-located workload:** `dividend-report-bot` (`~/dividend-analyzer`)

Because `src/main.py` is a one-shot script (runs monthly macro analysis on the 18th and weekly technical analysis on Sundays, then exits), running it via `docker compose run --rm financial-bot` from `cron` keeps idle RAM usage at **0 MB** while capping active runs at `700m` via `mem_limit`.

---

## Step 1: Merge Branches on GitHub

Review and merge the stacked branches in order (or merge `docs/cloud-deployment-plan` into `main` once satisfied):

1. `chore/cleanup-and-container-prep` — cleans up tracked artifacts, guards `update_requirements()` with `DISABLE_AUTO_UPDATE`, adds `--check` / `--check-imports` flags, adds `.env.example` and unit tests.
2. `feat/docker-setup` — adds `.dockerignore`, `Dockerfile` (Python 3.11 slim + `uv` + `tzdata` + fonts + `MPLBACKEND=Agg`), and `docker-compose.yml`.
3. `docs/cloud-deployment-plan` — adds this deployment guide.

---

## Step 2: Clone Repository on the Cloud VM

Connect to the VM:

```powershell
ssh -i "H:\projects\ORACLE VM KEYS\ssh-key-2026-03-12.key" ubuntu@158.178.131.241
```

Clone the repository into `/home/ubuntu/financial_bot`:

```bash
cd ~
git clone https://github.com/eyalRR/Dani-Cohen-FInancial-Bot.git financial_bot
cd ~/financial_bot
```

*(If deploying before merging to `main`, check out `feat/docker-setup` or `docs/cloud-deployment-plan`.)*

---

## Step 3: Create `.env` on the VM

Copy the template and fill in your real API keys and Telegram IDs:

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

Required variables for `--check` and normal operation:
- `TELEGRAM_BOT_TOKEN`
- `CHANNEL_ID_PRIVATE`
- `ANTHROPIC_API_KEY`

Optional variables (depending on which channels/features you enable):
- `TELEGRAM_CHAT_ID`, `CHANNEL_ID_PUBLIC`, `REPLICATE_API_TOKEN`, `INSTAGRAM_USERNAME`, `INSTAGRAM_PASSWORD`

---

## Step 4: Build & Smoke-Test the Docker Image

Build the image (uses `python:3.11-slim` + `uv` for fast, low-memory installation):

```bash
cd ~/financial_bot
docker compose build
```

Verify imports, timezone (`Asia/Jerusalem`), and `.env` configuration **without** sending Telegram messages or calling external LLMs:

```bash
docker compose run --rm financial-bot python src/main.py --check
```

Expected output includes:
- `Runtime imports OK (TZ=Asia/Jerusalem)`
- `All required env vars are configured.`

Optionally verify `date` inside the container:

```bash
docker compose run --rm financial-bot date
```

---

## Step 5: Schedule Automatic Execution via `cron`

Create a log directory on the VM so runs are easy to inspect:

```bash
mkdir -p ~/financial_bot/logs
```

`docker compose run --rm` removes the container after every run, so anything written only
inside the container (`run_history.log`, `analysis_history.csv`) would otherwise be lost
between runs. `docker-compose.yml` bind-mounts `./output` to `/app/output` (`OUTPUT_DIR`) so
these survive container removal and image rebuilds. Create it once, writable by the
container's `botuser`:

```bash
mkdir -p ~/financial_bot/output
chmod 777 ~/financial_bot/output
```

(`chmod 777` is the simplest fix for a bind mount, since `botuser`'s UID inside the container
won't generally match your host user. If you'd rather not open the directory to the whole VM,
`chown` it to `botuser`'s UID instead — check with `docker compose run --rm financial-bot id -u`.)

Note the two directories serve different purposes: `~/financial_bot/logs/cron.log` captures
the raw stdout/stderr of each cron invocation (including Docker/Compose errors before Python
even starts), while `~/financial_bot/output/run_history.log` is the bot's own structured,
timestamped application log, and `~/financial_bot/output/analysis_history.csv` is the
persisted analysis history. Keep both.

Open the user crontab:

```bash
crontab -e
```

Add a daily run at **07:00 UTC** (= **09:00 IST** in winter / **10:00 IDT** in summer).
Running between 06:00–20:00 UTC guarantees the calendar date and weekday in UTC match `Asia/Jerusalem`:

```cron
0 7 * * * cd /home/ubuntu/financial_bot && /usr/bin/docker compose run --rm financial-bot >> /home/ubuntu/financial_bot/logs/cron.log 2>&1
```

> **Tip:** `src/main.py` automatically checks `datetime.now().day == 18` (macro analysis) and `datetime.now().weekday() == 6` (Sunday technical analysis), and exits immediately on other days.

---

## Step 6: Operations & Maintenance

- **Inspect logs:**
  ```bash
  tail -n 100 ~/financial_bot/logs/cron.log
  ```
- **Manual one-off run:**
  ```bash
  cd ~/financial_bot && docker compose run --rm financial-bot
  ```
- **Update after pushing code changes to GitHub:**
  ```bash
  cd ~/financial_bot && git pull && docker compose build
  ```
- **Reclaim unused Docker build layers (if disk fills up over time):**
  ```bash
  docker system prune -f
  ```
