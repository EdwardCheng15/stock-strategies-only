# 股票排程部署到 Oracle Cloud

這台主機跑四個排程（週一至週五，台灣時間）：07:35 盤前 `premarket.py`、09:05／09:30 開盤檢查 `open_check.py`、18:15 盤後 `main.py`。原本的 GitHub Actions 排程已關閉，只保留手動「Run workflow」當備援（兩邊同時跑會重複推播）。
三個股票工作都限制記憶體（MemoryMax 600M／450M）並降低優先序，避免影響同主機的 OKX 機器人。
看紀錄：`journalctl -u stock-premarket -u stock-daily -u open-check@0905 -u open-check@0930 -n 80 --no-pager`

## 舊版說明（開盤檢查）

目前部署在 OKX 機器人那台（129.225.211.179，金鑰 `~/.ssh/oracle_okx`）的獨立資料夾 `~/stock-strategies-only`；
2026-12-14 建第二台免費主機時大阪 E2.1.Micro 容量不足。開盤檢查每天只跑兩次、各約一兩分鐘，不會干擾機器人。
上傳：`bash deploy/open-check/push.sh 129.225.211.179 ~/.ssh/oracle_okx`。以下第 1、2 節是日後改放獨立主機時的步驟。

## 1. 建立 SSH 金鑰（Mac，一次）
```bash
ssh-keygen -t ed25519 -f ~/.ssh/oracle_stock -N ""
```

## 2. 在 Oracle 主控台建主機（你自己操作）
1. Compute → Instances → Create instance，名稱例如 `stock-open-check`。
2. Image：Ubuntu 24.04；Shape：VM.Standard.E2.1.Micro（Always Free）。
3. Networking：用現有 VCN（跟 OKX 同一個即可），勾選指派公開 IPv4。
4. SSH keys：貼上 `~/.ssh/oracle_stock.pub` 的內容。
5. 建立後記下公開 IP。Always Free 最多 2 台 E2.1.Micro，這是第 2 台，費用仍為 0。

## 3. 準備 `.env`（放在 Mac 的 repo 根目錄，不會進 git）
需要這幾個變數（值與 GitHub Secrets 相同）：
```
FINMIND_TOKEN=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
GOOGLE_CREDS_JSON=   # 服務帳號 JSON 的完整內容（單行）
GOOGLE_SHEET_ID=
TOTAL_CAPITAL=148863
```

## 4. 上傳並安裝
```bash
cd ~/stock-strategies-only && bash deploy/open-check/push.sh <主機IP>
```
```bash
ssh -i ~/.ssh/oracle_stock ubuntu@<主機IP> 'bash ~/stock-strategies-only/deploy/open-check/server_setup.sh'
```
最後會印出兩個排程（09:05、09:30）。

## 日常
- 更新程式：再跑一次 push.sh。
- 看紀錄：`ssh -i ~/.ssh/oracle_stock ubuntu@<主機IP> "journalctl -u open-check@0905 -u open-check@0930 -n 50 --no-pager"`
- 手動試跑（不推播）：`... 'cd ~/stock-strategies-only && ~/.local/bin/uv run python open_check.py --phase 0905 --dry-run'`
- 暫停：`sudo systemctl disable --now open-check-0905.timer open-check-0930.timer`

## Telegram bot（/buy /sold /audit、截圖辨識）
2026-12-15 起跑在這台主機（`stock-bot.service`，常駐、自動重啟）。**同一時間只能有一個 bot 在輪詢**，所以 Mac 上的 launchd 版本已停用。
- 狀態：`ssh -i ~/.ssh/oracle_okx ubuntu@129.225.211.179 "systemctl status stock-bot --no-pager | head -8"`
- 紀錄：`ssh -i ~/.ssh/oracle_okx ubuntu@129.225.211.179 "journalctl -u stock-bot -n 40 --no-pager"`
- 更新程式後重啟：`... "sudo systemctl restart stock-bot"`
- 退回 Mac：先 `sudo systemctl disable --now stock-bot`，再在 Mac 執行 `launchctl enable gui/$(id -u)/com.edward.stockbot && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.edward.stockbot.plist`
