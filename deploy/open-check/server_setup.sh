#!/usr/bin/env bash
# 在 Oracle 主機上執行一次：時區、swap、uv、測試、試跑，然後啟用 09:05 / 09:30 排程。
# 用法（在主機上）：bash ~/stock-strategies-only/deploy/open-check/server_setup.sh
set -euo pipefail
cd "$HOME/stock-strategies-only"

echo "== 1/5 系統更新（不改系統時區：排程自帶 Asia/Taipei，同主機的 OKX 機器人不受影響）=="
sudo apt-get update -y
sudo apt-get install -y curl ca-certificates
sudo timedatectl set-ntp true || true

echo "== 2/5 小記憶體主機加 1GB swap（已有就略過）=="
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

echo "== 3/5 安裝 uv =="
if [ ! -x "$HOME/.local/bin/uv" ]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$HOME/.local/bin/uv"

echo "== 4/5 檢查設定、測試、試跑（不推播）=="
[ -f .env ] || { echo "找不到 .env：請先從 Mac 用 deploy/open-check/push.sh 上傳。"; exit 1; }
chmod 600 .env
"$UV" run pytest -q
"$UV" run --no-dev python open_check.py --phase 0905 --dry-run

echo "== 5/5 啟用排程 =="
sudo cp deploy/open-check/open-check@.service deploy/open-check/stock-daily.service deploy/open-check/stock-premarket.service deploy/open-check/stock-bot.service /etc/systemd/system/
sudo cp deploy/open-check/open-check-0905.timer deploy/open-check/open-check-0930.timer \
        deploy/open-check/stock-daily.timer deploy/open-check/stock-premarket.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now open-check-0905.timer open-check-0930.timer stock-daily.timer stock-premarket.timer
# stock-bot 只安裝、不自動啟動：同一時間只能有一個 bot 在輪詢（Mac 的要先停），啟動見 ORACLE.md
systemctl list-timers 'open-check-*' 'stock-*' --no-pager
echo
echo "完成。週一至週五 07:35 盤前、09:05／09:30 開盤檢查、18:15 盤後會自動執行。看紀錄：journalctl -u open-check@0905 -u open-check@0930 -n 50 --no-pager"
