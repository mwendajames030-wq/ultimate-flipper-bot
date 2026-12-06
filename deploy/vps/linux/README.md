# Linux VPS deployment (Termux-friendly)

This is the always-on path. One x86_64 Linux server runs MetaTrader 5 under
Wine in Docker, the bot loop connects to it over RPyC, and a small sync
container publishes `state.json` to GitHub for the Streamlit dashboard.

No Windows license, no RDP, no laptop. You manage everything from Termux over
SSH.

```
Termux ──ssh──> Linux VPS
                  ├─ mt5   patched gmag11 image (Wine + MT5, VNC on 127.0.0.1:3000)
                  ├─ bot   this repo, mt5linux RPC to mt5:8001, continuous loop
                  └─ sync  pushes state/state.json to GitHub every 5 minutes
```

Port `8001` (RPyC) is **never published**. The mt5linux bridge has no
authentication, so the bot reaches it only over the private Docker network.
The VNC UI is bound to `127.0.0.1:3000` and reached through an SSH tunnel.

---

## Requirements

- **x86_64** Linux. The Wine image does not support ARM, so Oracle ARM free
  instances are out.
- **2 GB RAM minimum**, 4 GB comfortable. The image pulls ~1.6 GB and Wine is
  memory-hungry. The bootstrap creates a 2 GB swap file if RAM is under 2 GB.
- **10 GB disk** minimum, 20 GB comfortable.
- Ubuntu 22.04/24.04 or Debian 12.
- Root SSH access.

Cheap options: Hetzner CX22 (2 GB, x86), Contabo VPS S, Netcup VPS 1000. A
2 GB x86 box is enough for MT5 + the bot.

---

## 1. Provision and bootstrap

Create the VPS, note its IP, then from Termux in this repo:

```bash
scp deploy/vps/linux/bootstrap.sh root@VPS_IP:/tmp/flipper-bootstrap.sh
ssh -t root@VPS_IP 'bash /tmp/flipper-bootstrap.sh'
```

The `-t` keeps stdin attached to your terminal so the credential prompts work.
Do **not** pipe the script with `ssh ... 'bash -s' < bootstrap.sh`; the script
would consume your answers as its own source.

The script is idempotent. It installs Docker, clones the repo to
`/opt/ultimate-flipper-bot`, asks for the MT5 and VNC credentials, writes
`.env`, and starts the three containers. It does not change your SSH or
firewall settings, so it cannot lock you out.

If you prefer to clone on the VPS first:

```bash
ssh root@VPS_IP
apt-get update && apt-get install -y git
git clone https://github.com/mwendajames030-wq/ultimate-flipper-bot.git /opt/ultimate-flipper-bot
cd /opt/ultimate-flipper-bot
bash deploy/vps/linux/bootstrap.sh
```

The prompts ask for:

| Prompt | Value |
|---|---|
| MT5 login | demo account number |
| MT5 password | demo password |
| MT5 server | `FxPro-MT5 Demo` |
| VNC username | `kanha` |
| VNC password | at least 6 characters |
| GitHub repo | `mwendajames030-wq/ultimate-flipper-bot` |
| GitHub token | fine-grained PAT with **Contents: read and write** |
| Symbols | `BITCOIN` |

The GitHub token is optional. Without it the bot still trades, but the
dashboard state stays stale.

---

## 2. First MT5 login (required)

MT5 is not logged in automatically. Do this once:

1. From Termux, open the tunnel:

   ```bash
   ssh -L 3000:127.0.0.1:3000 root@VPS_IP
   ```

   Keep that SSH session open.

2. Open `http://127.0.0.1:3000` in the phone browser.

3. Log in with the VNC username and password from the bootstrap.

4. Inside MetaTrader 5:
   - Log into the demo account.
   - Enable **AlgoTrading** (Ctrl+E or the AlgoTrading toolbar button).
   - Tools → Options → Expert Advisors:
     - Allow algorithmic trading: **on**
     - Disable automatic trading through the external Python API: **off**
   - Show `BITCOIN` in Market Watch.

5. Confirm the bot sees trading as enabled:

   ```bash
   cd /opt/ultimate-flipper-bot
   docker compose logs --tail=100 bot
   ```

   Look for `trade_allowed=True` and `tradeapi_disabled=False`.

The VNC password and MT5 session live in the `mt5_config` Docker volume, so
they survive container restarts.

### Stop the GitHub-hosted bot first

Before the VPS bot trades, disable the **MT5 Flipper Bot** workflow in GitHub
Actions (Actions → MT5 Flipper Bot → “…” → Disable workflow), or cancel its
current run and leave it disabled. Two bots connected to the same demo account
with the same magic number will fight over the same baskets.

The VPS sync container keeps publishing `state.json`, so the dashboard still
works with Actions disabled.

The MT5 image in `deploy/vps/linux/Dockerfile.mt5` is the upstream image with
one fix: `mt5linux` pinned to `0.2.3`. Upstream installs `mt5linux>=0.1.9`,
which now resolves to 1.x; 1.x dropped the `-w wine python.exe` bridge option,
so the RPyC server never starts. Do not “upgrade” the pin. The patched
`mt5-start.sh` and the upstream MIT license are in `deploy/vps/linux/`.
RPyC is pinned to `5.3.1` on both sides: it still supports the numpy arrays
that mt5linux 0.2.3 uses, and it is new enough for Python 3.11. NumPy is
pinned to `1.26.4` on both sides for identical array serialization.

---

## 3. Verify live state

```bash
cd /opt/ultimate-flipper-bot
./deploy/vps/linux/manage.sh status
./deploy/vps/linux/manage.sh logs bot
./deploy/vps/linux/manage.sh state
```

`state/state.json` should update every loop. The sync container pushes it to
GitHub every 5 minutes, and the dashboard picks it up.

Useful commands:

```bash
./deploy/vps/linux/manage.sh tunnel      # print the SSH VNC tunnel
./deploy/vps/linux/manage.sh restart
./deploy/vps/linux/manage.sh update      # git pull + rebuild + restart
./deploy/vps/linux/manage.sh sync-now    # publish state once immediately
./deploy/vps/linux/manage.sh backup      # tar state, logs and .env
./deploy/vps/linux/manage.sh logs mt5
```

---

## 4. Multi-timeframe behaviour

The VPS `.env` scans every timeframe:

```env
TIMEFRAME=M15
TIMEFRAMES=M1,M5,M15,M30,H1,H4
TREND_TIMEFRAME=auto
```

- Each timeframe is evaluated every loop.
- `TREND_TIMEFRAME=auto` walks one step higher for confirmation:
  M1→M15, M5→M30, M15→H1, M30→H4, H1→D1, H4→D1.
- When several timeframes have a valid signal at once, the highest timeframe
  wins; ties inside one timeframe go to the more stretched RSI.
- A symbol opens only one burst at a time, but existing baskets are managed
  with the ATR and trend context of the timeframe that opened them.
- `MAX_BURSTS_PER_DAY=0` means no fixed burst cap. The adaptive sizer decides
  basket count from equity, free margin, drawdown and signal strength.

The chart on the dashboard is `TIMEFRAME` (M15 by default), while the scan
table shows every timeframe.

---

## 5. Updating

```bash
cd /opt/ultimate-flipper-bot
./deploy/vps/linux/manage.sh update
```

This does `git pull --ff-only`, rebuilds the bot image, and restarts the
containers. `.env` and the `mt5_config` volume are untouched.

After changing `.env`:

```bash
./deploy/vps/linux/manage.sh restart
```

---

## 6. Troubleshooting

**`connection refused` on `mt5:8001`**
The MT5 container is still installing Wine/MetaTrader on first boot. This can
take 5–10 minutes. Watch `docker compose logs -f mt5` until the RPyC server
starts.

**`AutoTrading is disabled in the terminal`**
Open the VNC tunnel and press Ctrl+E inside MT5. Also confirm Tools → Options
→ Expert Advisors → Allow algorithmic trading is on.

**`The Python trade API is disabled`**
Uncheck “Disable automatic trading through the external Python API” in
Tools → Options → Expert Advisors.

**`symbol not found` or zero rates**
Add the symbol to Market Watch in the VNC session and wait for history to
download.

**VNC returns 401**
The VNC user/password did not match. Check `.env`, then:
`docker compose up -d --force-recreate mt5`. Changing VNC credentials on an
existing `/config` volume may require removing the volume, which also wipes
the MT5 login: `docker compose down -v` (destructive).

**Dashboard does not update**
Check `docker compose logs sync`. The usual causes are a missing `GH_TOKEN`,
a token without Contents:write, or the wrong `GITHUB_REPOSITORY`.

**High memory / OOM**
`free -h`, `docker stats`. Use a 4 GB VPS or keep the 2 GB swap file. The mt5
container is the heavy one.

**Disk filling up**
`docker system df`. Logs are capped at 10 MB × 3 per container. Remove old
images with `docker image prune -f`.

---

## 7. Security notes

- Never publish port `3000` or `8001` in the firewall. VNC stays on loopback;
  RPyC stays inside the compose network.
- `.env` is mode `600` and is git-ignored. Back it up encrypted.
- The GitHub token is only for `state.json`. Use a fine-grained PAT limited to
  this repository and Contents read/write.
- The repo is public today, so `state.json` exposes account name, balance and
  basket state. Move to a private repo if that matters.
- Rotate the MT5 password and VNC password if the VPS is ever rebuilt or
  shared.
