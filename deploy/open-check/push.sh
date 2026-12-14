#!/usr/bin/env bash
# 在 Mac 上執行：把程式與 .env 上傳到 Oracle 主機（股票開盤檢查專用，不是 OKX 那台）。
# 用法：bash deploy/open-check/push.sh <主機IP> [SSH私鑰路徑，預設 ~/.ssh/oracle_stock]
set -euo pipefail
HOST="${1:?用法：bash deploy/open-check/push.sh <主機IP> [私鑰路徑]}"
KEY="${2:-$HOME/.ssh/oracle_stock}"
cd "$(dirname "$0")/../.."
[ -f .env ] || { echo "找不到 .env（請放在 repo 根目錄）"; exit 1; }
chmod 600 .env  # 上傳前先收緊權限（rsync -a 會沿用本機權限）

echo "== 上傳到 ubuntu@$HOST =="
rsync -az --delete -e "ssh -i $KEY -o StrictHostKeyChecking=accept-new" \
  --exclude '.venv/' --exclude '.pytest_cache/' --exclude '__pycache__/' --exclude '.cache/' \
  --exclude '.superpowers/' --exclude 'positions.json' --exclude '.git/' \
  --exclude 'web/' --exclude '.github/' --exclude '.DS_Store' \
  ./ "ubuntu@$HOST:~/stock-strategies-only/"
ssh -i "$KEY" "ubuntu@$HOST" 'chmod 600 ~/stock-strategies-only/.env'
echo "完成。第一次部署請接著執行："
echo "  ssh -i $KEY ubuntu@$HOST 'bash ~/stock-strategies-only/deploy/open-check/server_setup.sh'"
echo "之後更新程式只要再跑一次 push.sh（排程會自動用新程式）。"
