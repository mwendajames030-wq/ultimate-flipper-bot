#!/usr/bin/env bash
# Ultimate Flipper — Android-friendly Linux VPS bootstrap.
#
# Run on a fresh Ubuntu/Debian x86_64 VPS as root. Keep stdin attached to the
# terminal so the credential prompts work:
#
#   scp deploy/vps/linux/bootstrap.sh root@VPS_IP:/tmp/flipper-bootstrap.sh
#   ssh -t root@VPS_IP 'bash /tmp/flipper-bootstrap.sh'
#
# Do not use `ssh ... 'bash -s' < bootstrap.sh`: stdin is then the script, not
# the keyboard, and the prompts cannot read your answers.
# It installs Docker, clones the bot, writes .env, and starts three containers:
#   mt5   — MetaTrader 5 under Wine with a browser VNC UI on loopback:3000
#   bot   — the continuous Flipper loop, talking to MT5 over RPyC on mt5:8001
#   sync  — publishes state.json to GitHub for the Streamlit dashboard
#
# MT5 is NOT logged in automatically. After the script finishes, open the VNC
# UI through an SSH tunnel from Termux, log into the demo account, enable
# AlgoTrading, and make the traded symbol visible in Market Watch.

set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/mwendajames030-wq/ultimate-flipper-bot.git}"
APP_DIR="${APP_DIR:-/opt/ultimate-flipper-bot}"
BRANCH="${BRANCH:-main}"

log() { printf '\n==> %s\n' "$*"; }
die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
# Escape a value for a double-quoted dotenv line.
dotenv_quote() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }

[ "$(id -u)" -eq 0 ] || die "run this script as root (ssh root@VPS or sudo bash)"

ARCH="$(uname -m)"
[ "$ARCH" = "x86_64" ] || die "MT5/Wine needs x86_64, this host is $ARCH"

if [ -r /etc/os-release ]; then
  . /etc/os-release
else
  die "/etc/os-release is missing"
fi
case "${ID:-}" in
  ubuntu|debian) ;;
  *) die "supported OS: Ubuntu or Debian, got ${ID:-unknown}" ;;
esac

MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
log "host: ${PRETTY_NAME:-$ID}, arch=$ARCH, memory=${MEM_MB}MB"
if [ "$MEM_MB" -lt 2048 ]; then
  log "memory is under 2GB; creating a 2GB swap file so Wine survives the build"
  if ! swapon --show | grep -q .; then
    fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi

log "installing base packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl gnupg git jq

if ! command -v docker >/dev/null 2>&1; then
  log "installing Docker Engine from download.docker.com"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${ID}/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
else
  log "Docker already installed"
  apt-get install -y docker-buildx-plugin docker-compose-plugin || true
fi

docker compose version >/dev/null 2>&1 || die "docker compose plugin is not available"
systemctl enable --now docker >/dev/null 2>&1 || true

if [ -d "$APP_DIR/.git" ]; then
  log "updating existing checkout at $APP_DIR"
  git -C "$APP_DIR" fetch origin "$BRANCH"
  git -C "$APP_DIR" checkout "$BRANCH"
  git -C "$APP_DIR" pull --ff-only origin "$BRANCH"
else
  log "cloning $REPO_URL into $APP_DIR"
  mkdir -p "$(dirname "$APP_DIR")"
  git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
fi

cd "$APP_DIR"
mkdir -p state logs
chmod 700 state logs

if [ -f .env ]; then
  log ".env already exists; keeping it"
  for key in MT5_LOGIN MT5_PASSWORD MT5_SERVER MT5_VNC_PASSWORD; do
    grep -q "^${key}=" .env || die ".env exists but is missing ${key}"
  done
else
  log "collecting MT5 and VNC settings"
  read -r -p "MT5 login (demo account number): " MT5_LOGIN
  read -r -s -p "MT5 password: " MT5_PASSWORD; echo
  read -r -p "MT5 server [FxPro-MT5 Demo]: " MT5_SERVER
  MT5_SERVER="${MT5_SERVER:-FxPro-MT5 Demo}"
  read -r -p "VNC username [kanha]: " MT5_VNC_USER
  MT5_VNC_USER="${MT5_VNC_USER:-kanha}"
  read -r -s -p "VNC password (min 6 chars): " MT5_VNC_PASSWORD; echo
  read -r -p "GitHub repo for state sync [mwendajames030-wq/ultimate-flipper-bot]: " GITHUB_REPOSITORY
  GITHUB_REPOSITORY="${GITHUB_REPOSITORY:-mwendajames030-wq/ultimate-flipper-bot}"
  read -r -s -p "GitHub token with Contents:write (blank to skip dashboard sync): " GH_TOKEN; echo
  read -r -p "Symbols [BITCOIN]: " SYMBOLS
  SYMBOLS="${SYMBOLS:-BITCOIN}"

  [ -n "$MT5_LOGIN" ] || die "MT5 login is required"
  [ -n "$MT5_PASSWORD" ] || die "MT5 password is required"
  [ -n "$MT5_VNC_PASSWORD" ] || die "VNC password is required"
  if [ "${#MT5_VNC_PASSWORD}" -lt 6 ]; then
    die "VNC password must be at least 6 characters"
  fi
  if ! [[ "$MT5_VNC_USER" =~ ^[a-z][a-z0-9_-]*$ ]]; then
    die "VNC username must be lowercase letters, digits, dash or underscore"
  fi

  umask 077
  cat > .env <<EOF
# ---------------------------------------------------------------------
# Credentials — never commit this file
# ---------------------------------------------------------------------
MT5_LOGIN=${MT5_LOGIN}
MT5_PASSWORD="$(dotenv_quote "$MT5_PASSWORD")"
MT5_SERVER="$(dotenv_quote "$MT5_SERVER")"
MT5_RPC_HOST=mt5
MT5_RPC_PORT=8001
MT5_TIMEOUT_MS=60000
MT5_CONNECT_RETRIES=5

# ---------------------------------------------------------------------
# VNC (browser UI bound to 127.0.0.1 only)
# ---------------------------------------------------------------------
MT5_VNC_USER="$(dotenv_quote "$MT5_VNC_USER")"
MT5_VNC_PASSWORD="$(dotenv_quote "$MT5_VNC_PASSWORD")"

# ---------------------------------------------------------------------
# Dashboard state publication
# ---------------------------------------------------------------------
GH_TOKEN="$(dotenv_quote "$GH_TOKEN")"
GITHUB_REPOSITORY="${GITHUB_REPOSITORY}"
GITHUB_REF_NAME=main
STATE_SYNC_INTERVAL=300

# ---------------------------------------------------------------------
# Strategy — multi-timeframe scan
# ---------------------------------------------------------------------
SYMBOLS=${SYMBOLS}
TIMEFRAME=M15
TIMEFRAMES=M1,M5,M15,M30,H1,H4
HISTORY_CANDLES=400
RSI_PERIOD=14
RSI_OVERSOLD=20
RSI_OVERBOUGHT=80
ATR_PERIOD=14
CONFIRM_REVERSAL=true
TREND_TIMEFRAME=auto
TREND_EMA_PERIOD=50
TRADE_HOURS_UTC=0-24
MAX_BURSTS_PER_DAY=0
SIGNAL_ON_CLOSED_CANDLES=true

# ---------------------------------------------------------------------
# Adaptive basket engine (no fixed burst/basket cap)
# ---------------------------------------------------------------------
BASE_LOT=0.01
MARTINGALE_MULT=1.3
MAX_LEVELS=6
GRID_STEP_ATR=1.25
GRID_STEP_MIN_POINTS=0
BASKET_TP_ATR=0.50
BASKET_TP_MIN_POINTS=0
BASKET_TP_SPREAD_MULT=3.0
BASKET_TP_LADDER_ATR=0.20
TP_UPDATE_TOLERANCE_POINTS=20
MAX_BASKETS_PER_SYMBOL=100
SIGNAL_RISK_PERCENT=3
BASKET_RISK_ATR=1.0
MAX_GLOBAL_VOLUME=10.0

# ---------------------------------------------------------------------
# Risk and execution
# ---------------------------------------------------------------------
MAX_DAILY_DRAWDOWN=15
MAX_TOTAL_VOLUME=2.0
MAX_SPREAD_POINTS=3000
FREE_MARGIN_BUFFER=0.5
BREAKER_CLOSE_SCOPE=bot
MAGIC=20261205
DEVIATION=500
DRY_RUN=false
STATE_FILE=state.json
LOG_FILE=logs/flipper.log
LOG_LEVEL=INFO
CHART_CANDLES=120
LOOP_INTERVAL=30
EOF
  chmod 600 .env
  log "wrote $APP_DIR/.env"
fi

VNC_USER_HINT="${MT5_VNC_USER:-the VNC user in .env}"

log "building and starting containers"
docker compose up -d --build

log "waiting for the bot container"
sleep 15
docker compose ps

VPS_IP="$(curl -fsS --max-time 10 https://api.ipify.org || hostname -I | awk '{print $1}')"
cat <<EOF

=====================================================================
 Ultimate Flipper is installed at ${APP_DIR}
=====================================================================

First-run MT5 login (required):

  1. From Termux, open an SSH tunnel:
       ssh -L 3000:127.0.0.1:3000 root@${VPS_IP}
  2. Open http://127.0.0.1:3000 in the phone browser.
  3. Log in with VNC user '${VNC_USER_HINT}' and the password you set.
  4. Inside MetaTrader, log into the demo account, enable AlgoTrading
     (Ctrl+E / the AlgoTrading toolbar button), and show the traded
     symbol in Market Watch.
  5. Confirm the bot log says trade_allowed=True.

Useful commands:

  cd ${APP_DIR}
  docker compose logs -f bot
  docker compose logs -f mt5
  docker compose ps
  ./deploy/vps/linux/manage.sh status
  ./deploy/vps/linux/manage.sh update

The dashboard reads this repo's state.json. If GH_TOKEN was left blank,
the sync container cannot publish live state.
EOF
