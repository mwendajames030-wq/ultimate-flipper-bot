#!/usr/bin/env bash
# Native (no Docker) bring-up for the Altare proot sandbox.
#
# Starts Xvfb, MetaTrader 5 under the proven Wine 7 image prefix, the state
# publisher, and the Ultimate Flipper control agent.  The agent owns the bot
# process from there, so the phone app can start/stop/flatten it.
#
# Safe to run repeatedly; only missing pieces are started.
set -u

APP_DIR=${APP_DIR:-/root/flipper}
MT5_ROOT=${MT5_ROOT:-/root/mt5rootfs}
export WINEPREFIX=${WINEPREFIX:-$MT5_ROOT/opt/wineprefix}
export WINEDEBUG=${WINEDEBUG:--all}
export WINEESYNC=0
export WINEFSYNC=0
export WINEDLLOVERRIDES="mscoree,mshtml="
export DISPLAY=${DISPLAY:-:99}
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp/runtime-root}
mkdir -p "$XDG_RUNTIME_DIR"
chmod 700 "$XDG_RUNTIME_DIR"
# Xvfb refuses to create this when proot's euid is not 0.
mkdir -p /tmp/.X11-unix
chmod 1777 /tmp/.X11-unix

# Values may contain spaces (MT5_SERVER), so do not `source` the file.
load_env() {
  [ -f "$1" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      ""|"#"*) continue ;;
      *=*) ;;
      *) continue ;;
    esac
    key=${line%%=*}
    value=${line#*=}
    export "$key=$value"
  done < "$1"
}
load_env "$APP_DIR/.env"

WINE_BIN=${WINE_BIN:-$MT5_ROOT/opt/wine-stable/bin/wine64}
BOT_WINE=${BOT_WINE:-$WINE_BIN}
BOT_PYTHON=${BOT_PYTHON:-C:\\Python311\\python.exe}

# Wine 7 from the image keeps its Unix and Windows drivers in separate dirs.
# Without both on WINEDLLPATH the display driver loads but cannot open a window.
UNIX_DIR=$(find "$MT5_ROOT/opt/wine-stable" -type d -name x86_64-unix 2>/dev/null | head -1)
WIN_DIR=$(find "$MT5_ROOT/opt/wine-stable" -type d -name x86_64-windows 2>/dev/null | head -1)
if [ -n "$UNIX_DIR" ] && [ -n "$WIN_DIR" ]; then
  export WINEDLLPATH="$UNIX_DIR:$WIN_DIR"
fi

log() { echo "$(date -Is) $*" >> /root/supervisor.log; }

# Xvfb
if ! pgrep -x Xvfb >/dev/null; then
  log "starting Xvfb"
  nohup Xvfb :99 -screen 0 1280x800x24 -nolisten tcp >/root/xvfb.log 2>&1 &
  sleep 2
fi

# Find the terminal (image layouts differ).
TERMINAL=$(find "$WINEPREFIX/drive_c" -maxdepth 7 -iname terminal64.exe 2>/dev/null | head -1)
if [ -z "$TERMINAL" ]; then
  log "terminal64.exe not found under $WINEPREFIX"
  exit 1
fi
MT5_DIR=$(dirname "$TERMINAL")

# Kill any LiveUpdate payload before the terminal can restart into it.
if [ -d "$MT5_DIR/liveupdate" ]; then
  find "$MT5_DIR/liveupdate" -mindepth 1 -delete 2>/dev/null || true
fi

# Login + AlgoTrading config, UTF-16LE like the GitHub workflow writes it.
python3 - <<"PY"
import os
ini = (
    "[Common]\r\n"
    f"Login={os.environ.get('MT5_LOGIN','')}\r\n"
    f"Password={os.environ.get('MT5_PASSWORD','')}\r\n"
    f"Server={os.environ.get('MT5_SERVER','')}\r\n"
    "KeepPrivate=1\r\n"
    "NewsEnable=0\r\n"
    "[Experts]\r\n"
    "AllowLiveTrading=1\r\n"
    "Enabled=1\r\n"
    "Api=0\r\n"
    "Account=0\r\n"
    "Profile=0\r\n"
)
path = os.path.join(os.environ["WINEPREFIX"], "drive_c", "mt5", "start.ini")
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-16") as handle:
    handle.write(ini)
PY

# Terminal.  Use -x because a stale shell wrapper can contain the string
# "terminal64.exe" and fool pgrep -f.
if ! pgrep -x terminal64.exe >/dev/null; then
  log "starting terminal: $TERMINAL"
  ( cd "$MT5_DIR" && nohup "$WINE_BIN" terminal64.exe "/config:C:\\mt5\\start.ini" >>/root/mt5.log 2>&1 & )
fi
sleep 45

# Dashboard state publisher.
if ! pgrep -f "scripts/state_sync.py" >/dev/null; then
  log "starting state sync"
  ( cd "$APP_DIR" && nohup python3 scripts/state_sync.py >>/root/state_sync.log 2>&1 & )
fi

# Control agent.  It owns main.py; do not start the bot here.
if ! pgrep -f "agent.agent" >/dev/null; then
  log "starting control agent"
  (
    cd "$APP_DIR" || exit 1
    BOT_WINE="$BOT_WINE" BOT_PYTHON="$BOT_PYTHON" \
      nohup python3 -m agent.agent >>/root/agent.log 2>&1 &
  )
  sleep 2
fi

# Keep logs from filling the disk.
for f in /root/mt5.log /root/agent.log /root/state_sync.log /root/supervisor.log "$APP_DIR/agent/bot.out"; do
  if [ -f "$f" ] && [ "$(stat -c%s "$f")" -gt 10485760 ]; then
    tail -c 5000000 "$f" > "$f.tmp" && mv "$f.tmp" "$f"
  fi
done
