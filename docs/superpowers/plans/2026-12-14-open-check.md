# 開盤檢查 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 週一至週五 09:05、09:30 在 Oracle 主機上比對 BUY / WATCH / 持股的開盤表現，推播 Telegram 並把開盤資料寫進 Performance。

**Architecture:** `stock_strategies/realtime.py` 只負責抓與解析證交所 MIS 報價；`stock_strategies/open_check.py` 是純邏輯（清單組裝、判斷、訊息、Performance 欄位），全部可用假資料測；repo 根目錄 `open_check.py` 是入口（`--phase 0905|0930`、`--dry-run`），接 Sheets／FinMind／Telegram。部署檔放 `deploy/open-check/`，沿用 okx-v2-bot 的 push.sh + server_setup.sh + systemd 做法。

**Tech Stack:** Python 3.12、pandas、requests、pytest（`uv run`）、systemd timer

**Spec:** `docs/superpowers/specs/2026-12-12-open-check-design.md`

## Global Constraints
- 只通知、不下單；不改既有進出場規則（持股開盤跌破停損只預警）。
- 每天最多 2 則：09:05、09:30；09:30 只列有狀況的股票，沒有狀況就不發。
- 報價：`https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch=...&json=1&delay=0`；上市 `tse_{id}.tw`、上櫃 `otc_{id}.tw`、加權 `tse_t00.tw`；每請求 ≤ 50 檔；每次執行 ≤ 3 請求。
- 報價欄位：`o` 開盤、`z` 最新（`-` 表示當下無成交）、`y` 昨收、`u` 漲停、`w` 跌停、`v` 累計量（張）、`a`/`b` 五檔賣／買價（`_` 分隔）、`d` 日期 `YYYYMMDD`。
- 放棄價 = 昨收 × 1.035（沿用 Performance 的 `gap_cap`）；停損價取 Signals 同日 `stop_loss_price`。
- 持股停損：`peak_price ≥ avg_cost × (1 + breakeven_trigger_pct)` → 停損 = 成本，否則 = 成本 × (1 − `stop_pct`)；排除 CORE_HOLDINGS。
- 假日：MIS `d` ≠ 今天（Asia/Taipei）→ 不推播、正常結束。
- Performance 新欄位：`open_px`、`open_check`、`open_vol_ratio`、`px_0930`、`fade_0930`、`taiex_open_pct`、`night_pct`。
- 主機：新 Oracle Always Free VM.Standard.E2.1.Micro，時區 Asia/Taipei；`.env` 與服務帳號由使用者上傳。

## Review Focus
1. MIS 某檔回傳 `o`/`z` 為 `-`（開盤前幾秒尚未成交）→ 該檔標「尚無成交價」，其他股票照常判斷。
2. 上市／上櫃判斷錯：同時查 `tse_` 與 `otc_`，以有回傳者為準 → 不需要股票類別表。
3. 盤前沒跑（Performance `premarket` 全空）→ BUY 清單退回 Signals 當批 `action == BUY`，並在訊息註明。
4. Sheets 或 MIS 失敗 → 推一則「開盤資料取得失敗，請自行確認」，結束碼 0。
5. 09:30 時 Performance 尚無 09:05 寫入的 `open_px`（09:05 失敗）→ 用 MIS 的 `o` 補。

---

### Task 1: 即時報價解析

**Files:**
- Create: `stock_strategies/realtime.py`
- Test: `tests/test_realtime.py`（fixture `tests/fixtures/mis_sample.json`，2026-12-14 11:31 實際回應：2330、8069、t00、2317）

**Interfaces:**
- Produces: `@dataclass Quote(stock_id: str, name: str, date: str, open: float|None, last: float|None, prev_close: float|None, limit_up: float|None, limit_down: float|None, volume_lots: float|None, best_ask: float|None, best_bid: float|None)`
- Produces: `parse_quotes(payload: dict) -> dict[str, Quote]`（key：股票代號，加權為 `"t00"`）
- Produces: `Quote.price -> float|None`：`last`，沒有就 `best_bid`，再沒有就 `open`
- Produces: `fetch_quotes(ids: list[str], get=requests.get) -> dict[str, Quote]`（每檔同時查 tse/otc，加上 t00；每請求 ≤ 50 個代碼）

- [ ] **Step 1: 失敗測試**：`test_parse_fixture`（2330：open 2045.0、last None、price == 2040.0（best_bid）、prev_close 2010.0、limit_up 2210.0、volume_lots 16410；8069 last 137.5；`"t00"` open 37321.96、prev_close 36814.39）；`test_dash_fields_are_none`；`test_fetch_batches_tse_and_otc`（假 get 記錄請求：60 個代號 → ≥ 2 個請求、每個 ≤ 50、含 `tse_t00.tw`）
- [ ] **Step 2:** `uv run pytest tests/test_realtime.py -q` → FAIL（module 不存在）
- [ ] **Step 3:** 實作；`fetch_quotes` 用 `get(url, params=..., headers={"User-Agent": "Mozilla/5.0"}, timeout=10)`
- [ ] **Step 4:** PASS
- [ ] **Step 5:** commit

### Task 2: 判斷規則（第 1~9 項）

**Files:**
- Create: `stock_strategies/open_check.py`
- Test: `tests/test_open_check.py`

**Interfaces:**
- Consumes: `Quote`
- Produces:
  - `buy_list(perf: list[dict], signals: list[dict], batch_day: str) -> tuple[list[dict], bool]`：每筆 `{stock_id, name, gap_cap, stop_price, signal_score, position_size_pct, industry?}`；第二值 True 表示退回 Signals（Review Focus 3）
  - `watch_list(signals, batch_day, n=6) -> list[dict]`
  - `judge_buy(q: Quote|None, gap_cap: float, stop_price: float|None) -> str`：`"可進場" | "跳空放棄" | "跌破停損" | "無法成交" | "尚無成交價"`；無法成交 = `open == limit_up` 且 `best_ask is None`
  - `holding_stop(pos: dict, be_pct: float) -> float`；`holding_alerts(positions, quotes, be_pct) -> list[dict]`（開盤 ≤ 停損者，含 `pct_below`）
  - `night_mismatch(night_pct: float|None, taiex_open_pct: float|None) -> str|None`：兩者異號且 `abs(night_pct) ≥ 0.5` → 「開盤與夜盤方向相反」
  - `vol_ratio(volume_lots: float|None, avg20_shares: float|None) -> float|None` = 張 × 1000 ÷ 20 日均量
  - `fades(rows: list[dict], quotes) -> list[dict]`：09:30 價 < 開盤 → `fade`；< 昨收 → `below_prev`
  - `watch_triggers(watch: list[dict], quotes, hist: dict[str, dict]) -> list[str]`：價 > 前 20 日最高收盤 且 `vol_ratio ≥ 0.5`
- [ ] **Step 1: 失敗測試**（每個函式至少一正一反）：`test_judge_buy_gap_skip`（gap_cap 433.15、open 436 → 跳空放棄）、`test_judge_buy_ok`（元太 open 135.5、gap 139.72 → 可進場）、`test_judge_buy_below_stop`、`test_judge_buy_locked_limit_up`、`test_judge_buy_no_trade_yet`；`test_buy_list_uses_premarket_confirmed`、`test_buy_list_falls_back_to_signals`；`test_holding_stop_breakeven`（cost 100、peak 106、be 0.06 → 100）、`test_holding_alerts_excludes_core`；`test_night_mismatch`（+2.77 vs −0.3 → 訊息；+0.3 vs −0.3 → None）；`test_vol_ratio`；`test_fades`；`test_watch_triggers`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作（純函式，不打網路）
- [ ] **Step 4:** PASS
- [ ] **Step 5:** commit

### Task 3: 訊息與 Performance 欄位（第 10 項）

**Files:**
- Modify: `stock_strategies/open_check.py`、`stock_strategies/sheet.py`（`PERFORMANCE_HEADERS` 末尾加 7 欄）
- Test: `tests/test_open_check.py`

**Interfaces:**
- Produces: `format_0905(ctx: dict) -> str`、`format_0930(ctx: dict) -> str | None`（沒有狀況回 None）
- Produces: `mark_perf(perf: list[dict], batch_day: str, phase: str, quotes, extra: dict) -> int`：只改 `signal_date == batch_day` 的列（任何 kind）；0905 寫 `open_px`、`open_check`（僅 BUY）、`open_vol_ratio`、`taiex_open_pct`、`night_pct`；0930 寫 `px_0930`、`fade_0930`，`open_px` 空時用 `o` 補；回傳更新列數
- ctx 鍵：`date, taiex_open_pct, night_pct, night_note, buys(list with verdict/open/gap_cap/stop/vol_ratio/alloc), fallback, exposure_note, holdings, watch(list with open_pct)`；0930：`fades, triggers`
- [ ] **Step 1: 失敗測試**：`test_format_0905_contains_verdicts`（含「⛔ 3163」「✅ 8069」「開盤與夜盤方向相反」）、`test_format_0930_none_when_quiet`、`test_mark_perf_0905_and_0930`（0930 補 open_px）、`test_headers_extended`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作（Telegram Markdown，沿用 `md_safe`）
- [ ] **Step 4:** PASS（全套 `uv run pytest -q`）
- [ ] **Step 5:** commit

### Task 4: 入口程式

**Files:**
- Create: `open_check.py`（repo 根目錄）
- Test: `tests/test_open_check_main.py`

**Interfaces:**
- Consumes: Task 1~3；`premarket_confirm.latest_batch`、`sheet.read_latest_signals/read_performance/write_performance`、`portfolio_guard.load_positions`、`night_session.get_night_session`、`premarket._allocate`（第 4 項）、`data.get_price_history`（20 日均量、前 20 日最高收盤）、`notify.send_telegram`、`loader.merge_params`
- Produces: `main(argv: list[str]) -> int`；`--phase 0905|0930`（必填）、`--dry-run`（印出不送、不寫 Sheets）
- [ ] **Step 1: 失敗測試**（全部 monkeypatch 外部呼叫）：`test_holiday_skips`（報價 d ≠ 今天 → 不送、回 0）、`test_failure_sends_notice`（MIS 例外 → 送「開盤資料取得失敗」、回 0）、`test_dry_run_prints_not_sends`、`test_0930_quiet_sends_nothing`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作
- [ ] **Step 4:** PASS
- [ ] **Step 5:** commit

### Task 5: 部署檔

**Files:**
- Create: `deploy/open-check/push.sh`、`deploy/open-check/server_setup.sh`、`deploy/open-check/open-check@.service`、`deploy/open-check/open-check-0905.timer`、`deploy/open-check/open-check-0930.timer`、`deploy/open-check/ORACLE.md`

- 排程：`OnCalendar=Mon..Fri 09:05` / `09:30`，`Persistent=false`；service 為 oneshot，`ExecStart=uv run --no-dev python open_check.py --phase %i`
- server_setup：時區 Asia/Taipei、1GB swap、uv、`uv run pytest -q`、`open_check.py --phase 0905 --dry-run`、啟用兩個 timer
- push.sh：rsync repo（排除 `.venv`、`.cache`、`positions.json`）＋ `.env`，chmod 600
- ORACLE.md：使用者在 Oracle 主控台建第二台 VM（同 OKX 的步驟、另一把 SSH key `~/.ssh/oracle_stock`）、`.env` 需含 FINMIND_TOKEN、TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID、GOOGLE_CREDS_JSON、GOOGLE_SHEET_ID、TOTAL_CAPITAL
- [ ] **Step 1:** `bash -n` 檢查兩個腳本語法；`systemd-analyze` 不可用時目視核對
- [ ] **Step 2:** commit

### Task 6: 實際資料試跑
- [ ] **Step 1:** 在 Mac 執行 `uv run python open_check.py --phase 0905 --dry-run` 與 `--phase 0930 --dry-run`（用今天的真實 Sheets 與 MIS），檢查訊息內容合理
- [ ] **Step 2:** 全套測試、整體審查、修正
- [ ] **Step 3:** 交使用者：推上 GitHub、建 Oracle VM、上傳 `.env`、執行 server_setup
