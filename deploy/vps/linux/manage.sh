#!/usr/bin/env bash
# Ultimate Flipper — manage the Linux/Docker deployment from Termux over SSH.
#
#   ./deploy/vps/linux/manage.sh status
#   ./deploy/vps/linux/manage.sh logs [bot|mt5|sync]
#   ./deploy/vps/linux/manage.sh restart
#   ./deploy/vps/linux/manage.sh update
#   ./deploy/vps/linux/manage.sh tunnel
#   ./deploy/vps/linux/manage.sh state
#   ./deploy/vps/linux/manage.sh sync-now
#   ./deploy/vps/linux/manage.sh backup

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/../../.." && pwd)"
cd "$APP_DIR"

command="${1:-status}"
service="${2:-bot}"

compose() {
  docker compose "$@"
}

vps_ip() {
  curl -fsS --max-time 10 https://api.ipify.org 2>/dev/null \
    || hostname -I | awk '{print $1}'
}

case "$command" in
  status)
    compose ps
    echo
    if [ -f state/state.json ]; then
      jq -r '"status=\(.last_run.status // "-")  mode=\(.mode // "-")  equity=\(.account.equity // "-")  balance=\(.account.balance // "-")  baskets=\((.baskets // []) | length)  updated=\(.last_run.finished_at // "-")"' state/state.json
    else
      echo "state/state.json does not exist yet"
    fi
    ;;

  logs)
    compose logs -f --tail=200 "$service"
    ;;

  up)
    compose up -d --build
    compose ps
    ;;

  down)
    compose down
    ;;

  restart)
    compose restart
    compose ps
    ;;

  update)
    git fetch origin main
    git checkout main
    git pull --ff-only origin main
    compose up -d --build
    compose ps
    ;;

  tunnel)
    echo "Run this from Termux, then open http://127.0.0.1:3000 :"
    echo
    echo "  ssh -L 3000:127.0.0.1:3000 root@$(vps_ip)"
    ;;

  state)
    jq . state/state.json
    ;;

  sync-now)
    compose exec -T sync python scripts/state_sync.py --once
    ;;

  backup)
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    mkdir -p backups
    chmod 700 backups
    tar -czf "backups/flipper-${stamp}.tar.gz" state logs .env
    chmod 600 "backups/flipper-${stamp}.tar.gz"
    echo "wrote backups/flipper-${stamp}.tar.gz"
    ;;

  credentials)
    echo "Edit $APP_DIR/.env, then run:"
    echo "  ./deploy/vps/linux/manage.sh restart"
    ;;

  *)
    echo "unknown command: $command" >&2
    echo "use: status | logs | up | down | restart | update | tunnel | state | sync-now | backup | credentials" >&2
    exit 1
    ;;
esac
