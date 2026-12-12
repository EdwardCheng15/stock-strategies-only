# 開盤檢查（Oracle Cloud）設計

日期：2026-12-12　狀態：待確認　實作：下週

## 目的
盤前清單只說「開盤高於多少就放棄」，9:00 仍要使用者自己盯盤比對。開盤檢查在開盤後自動比對
BUY / WATCH / 持股是否照預期，推播到 Telegram，並把開盤資料記進 Performance，
累積證據判斷哪些開盤觀察值得變成規則。系統只通知、不下單（使用者規則）。

## 範圍（使用者決定：十項全做、6~9 也推播）
| # | 項目 | 時間 | 動作 |
|---|---|---|---|
| 1 | BUY 開盤價 vs 放棄價（昨收 ×1.035） | 09:05 | ✅可進場 / ⛔跳空放棄 |
| 2 | BUY 開盤價 vs 停損價 | 09:05 | ⚠️開盤已跌破停損，不進場 |
| 3 | 一字漲停（開盤＝漲停價且無賣單） | 09:05 | 🔒無法成交 |
| 4 | 依當下持股重算水位與同產業上限 | 09:05 | 額度滿則提醒 |
| 5 | 持股開盤跌破停損 | 09:05 | 預警（出場仍依收盤規則，不改規則） |
| 6 | 加權開盤 vs 夜盤預期 | 09:05 | 方向不一致時提醒 |
| 7 | 開高走低：09:30 價 < 開盤價（或 < 昨收） | 09:30 | 列出走弱個股 |
| 8 | 開盤量能：09:05 累計量 ÷ 20 日均量 | 09:05 | 顯示並記錄 |
| 9 | WATCH 盤中站上前 20 日最高收盤且量能放大 | 09:30 | 「可能明天轉 BUY」 |
| 10 | 寫進 Performance | 09:05 / 09:30 | 新欄位（見下） |

## 主機與排程
- 另開一台 Oracle Always Free VM.Standard.E2.1.Micro（Ubuntu 24.04），不與 OKX 機器人共用。
- systemd timer：週一至週五 09:05、09:30（Asia/Taipei）。假日：報價日期 ≠ 今天 → 安靜結束。
- 程式碼：git clone 本 repo（公開；日後改私人時改用 deploy key）。`.env` 與 Google 服務帳號 JSON 由使用者自己放上主機。
- 盤後（GitHub Actions）、盤前（GitHub Actions）、Telegram bot（Mac）維持不動；三者時間不重疊。整套搬遷另議。

## 資料來源
- 即時報價：證交所 MIS 報價（`mis.twse.com.tw/stock/api/getStockInfo.jsp`，上市 `tse_XXXX.tw`、上櫃 `otc_XXXX.tw`、加權 `tse_t00.tw`）。每次執行 ≤ 3 個請求（每請求 ≤ 50 檔）。欄位（開盤、最新、昨收、漲停價、累計量、五檔）於實作第一步以實際回應確認。
- BUY 清單：Performance 中 signal_date = 最近一批、kind = BUY、premarket 以「確認」開頭者；停損價取自 Signals 同日同股。
- WATCH 清單：Signals 最近一批 action = WATCH，依分數取前 6 名。
- 持股：Positions（排除 CORE_HOLDINGS）；停損價沿用持倉健檢的計算。
- 夜盤：沿用 night_session 模組重新取得（不需盤前存檔）。
- 20 日均量 / 前 20 日最高收盤：FinMind 日 K（伺服器端快取，每日約 30 檔，免費額度足夠）。

## Performance 新欄位（只補在當天 BUY / BLOCKED / BASELINE 紀錄上）
`open_px`、`open_check`（可進場/跳空放棄/跌破停損/無法成交）、`open_vol_ratio`、`px_0930`、
`fade_0930`（09:30 低於開盤）、`taiex_open_pct`、`night_pct`。既有欄位與統計不變。

## 失敗處理
- 報價抓不到 → 推播「開盤資料取得失敗，請自行確認」，不重試轟炸。
- Sheets 讀不到 → 同上；寫入 Performance 失敗只記 log，不影響推播。
- 推播一律用現有 send_telegram（同一個 bot token 只送訊息，與 Mac 上的 bot 輪詢不衝突）。

## 非目標 / 反目標
- 不下單、不改現有進出場規則（第 5 項只預警）。
- 不把 6~9 直接變成 BUY/出場條件；先累積 30 筆以上再用數據決定。
- 反目標：訊息過多變成雜訊 → 每天最多 2 則（09:05、09:30），09:30 只列有狀況的股票。

## 留給實作計畫
- MIS 回應欄位與漲停判斷細節、上市/上櫃代碼判斷（TaiwanStockInfo type）。
- 測試：以實際回應存成的 fixture 測解析、清單組裝、訊息格式；不在測試中打外部網路。
- Oracle 建機步驟沿用 okx-v2-bot/deploy 的做法。
