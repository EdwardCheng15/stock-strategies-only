# 開盤檢查部署到 Oracle Cloud（第二台免費主機）

這台只跑開盤檢查（09:05、09:30），**不是** OKX 機器人那台（129.225.211.179），兩者不要放在一起。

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
- 看紀錄：`ssh -i ~/.ssh/oracle_stock ubuntu@<主機IP> "journalctl -u 'open-check@*' -n 50"`
- 手動試跑（不推播）：`... 'cd ~/stock-strategies-only && ~/.local/bin/uv run python open_check.py --phase 0905 --dry-run'`
- 暫停：`sudo systemctl disable --now open-check-0905.timer open-check-0930.timer`
