#!/usr/bin/env bash
# 用法：./deploy/deploy.sh root@your-server-ip
set -euo pipefail
HOST="${1:?请传入目标服务器，例如：./deploy/deploy.sh root@your-server-ip}"
REMOTE_DIR="${2:-/opt/use-or-lose}"

rsync -avz --exclude '.venv' --exclude '__pycache__' --exclude '.git' --exclude '*.pyc' --exclude 'data' --exclude '.env' \
  ./ "$HOST:$REMOTE_DIR/"
ssh "$HOST" "systemctl restart expiring-saves && sleep 2 && journalctl -u expiring-saves -n 10 --no-pager"
