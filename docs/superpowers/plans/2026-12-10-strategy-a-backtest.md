# 策略 A 回測 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用全市場、還原除權息的日 K，回測策略 A（A0~A3、R2）與對手 B、0050 買進持有，依設計文件的四條判定標準給出「通過／不通過／證據不足」。

**Architecture:** 暫存程式放在 repo 內的 `scratch_strategy_a/`（只加進 `.git/info/exclude`，不進 git，結案後刪除）。資料一律經 `stock_strategies.cache.fetch_finmind_cached` 抓取並落在既有 `.cache/`，可中斷續抓。訊號以「日期 × 股票」寬表向量化計算；組合模擬逐日事件迴圈。

**Tech Stack:** Python 3.12、pandas、numpy、pytest（`uv run`）

**Spec:** `docs/superpowers/specs/2026-12-10-strategy-a-momentum-design.md`

## Global Constraints

- 回測／對照腳本不進 git、跑完刪除（使用者規則）；只有本計畫與設計文件進 git
- 只用訊號當時可知的資料；財報可用日 Q1→5/15、Q2→8/14、Q3→11/14、Q4→次年 3/31；月營收次月 10 日後
- 股票範圍：上市＋上櫃 4 碼普通股，排除 ETF／權證／特別股／存託憑證；前 20 日平均成交金額 ≥ 5,000 萬元；含 2016 年後下市股
- 大盤多頭：加權收盤 > 60MA 且 60MA > 20 個交易日前的 60MA
- 強勢：126 日報酬為當日範圍前 10% 且 > 0050 同期；收盤距 252 日最高收盤 ≤ 10%
- 觸發：收盤 > 前 20 日最高收盤（不含當日）；前 20 日 (最高−最低)/收盤 ≤ 20%；量 ≥ 前 20 日均量 × 1.5
- 進場隔日開盤；開盤 > 訊號日收盤 × 1.035 放棄
- 出場：停損 2.5×ATR14 夾在 4%~15%（`risk.stop_pct_from_atr`）；+10% 後保本；保本後收盤破 60MA 隔日開盤出；最長 250 交易日
- 部位 min(2%/停損, 20%)；最多 5 檔；總曝險 100%；同產業 40%；同日依 126 日報酬排序
- 資金 148,863 元；來回成本 0.47% ＋ 每邊滑價 0.1%；手續費 0.1425% 最低 20 元；整數股（零股可）
- B：大盤多頭持有 0050、否則現金，隔日開盤切換；ETF 交易稅 0.1% ＋ 手續費
- 開發期 2016-01-01 ~ 2024-12-31；保留驗證期 2025-01-01 ~ 最新；驗證期只跑一次
- 可調參數僅：排名門檻 {5%,10%,20%}、突破天數 {20,40,55}、保本門檻 {6%,10%,15%}；開發期依 Calmar 選
- 判定：(1) 兩期 Calmar 皆 > B (2) 兩期最大回撤皆 ≤ 0050 持有 (3) 拿掉最賺 3 筆平均每筆 > 0 (4) 驗證期 ≥ 20 筆，否則「證據不足」
- 測試組只有兩期 Calmar 皆 > A0 才保留；A1~A3 在流動性前 500 檔上與同 500 檔的 A0 比

## Review Focus

1. 除權息日：未還原會在除息日出現假跌、誤觸停損 → `adjust_prices` 測試除息日前後價格連續
2. 停牌／無成交日（列缺失）：持股遇到缺日不得出場或報錯，持有天數照交易日算 → sim 測試
3. 下市股：下市前最後一日仍持有 → 以最後收盤強制出場並記 `exit_reason="下市"` → sim 測試
4. 開盤漲停或跳空 > 3.5%：不得成交 → 已由放棄規則涵蓋，sim 測試
5. 資料不足（上市未滿 252 日）：不得產生強勢訊號 → signals 測試

---

### Task 1: 全市場資料下載（背景、可續抓）

**Files:**
- Create: `scratch_strategy_a/fetch_all.py`、`scratch_strategy_a/universe.py`
- Test: `scratch_strategy_a/tests/test_universe.py`

**Interfaces:**
- Produces: `universe.common_stocks(info: pd.DataFrame, delisted: pd.DataFrame, since="2016-01-01") -> pd.DataFrame`（欄位 stock_id, name, industry, delisted_date|NaT）
- Produces: `fetch_all.main()`：依序對每檔抓 `TaiwanStockPrice`、`TaiwanStockDividendResult`（start 2015-06-01），遇 `FinMindRateLimitError` 睡到下個整點續抓，已有快取者跳過；另抓 TAIEX 與 0050（0050 也要抓除權息，B 與買進持有都用還原價）

- [ ] **Step 1: 寫失敗測試** `test_common_stocks_filters`：輸入含 `2330`、`0050`、`00632R`、`2881A`、`9103`(存託)、`3629` 與一筆 2018 下市 `1234`、一筆 2014 下市 `5678` → 回傳代號集合 == {`2330`,`3629`,`1234`}，`1234` 的 delisted_date == 2018 日期
- [ ] **Step 2:** `uv run pytest scratch_strategy_a/tests -q` → FAIL（module 不存在）
- [ ] **Step 3:** 實作 `common_stocks`：4 碼純數字、首碼不為 0、排除產業別含「存託憑證」者、下市日 < since 者排除
- [ ] **Step 4:** 測試 PASS
- [ ] **Step 5:** `.git/info/exclude` 加 `scratch_strategy_a/`；`git status` 不出現該資料夾
- [ ] **Step 6:** 背景執行 `uv run python scratch_strategy_a/fetch_all.py`（run_in_background），印出進度「已完成 n/N」；預期總計約 8 小時

### Task 2: 還原除權息價格

**Files:**
- Create: `scratch_strategy_a/prices.py`
- Test: `scratch_strategy_a/tests/test_prices.py`

**Interfaces:**
- Produces: `adjust_prices(px: pd.DataFrame, div: pd.DataFrame) -> pd.DataFrame`（同欄位 open/high/low/close，volume 不變；向後還原：除權息日之前的價格乘以 `reference_price / before_price`，連乘）
- Produces: `load_panel(ids: list[str]) -> dict[str, pd.DataFrame]`（keys: open, high, low, close, volume, turnover；index=交易日，columns=stock_id，已還原）

- [ ] **Step 1: 寫失敗測試** `test_adjust_removes_dividend_gap`：收盤 [100,100,96,96]，第 3 天除息 before 100 / reference 96 → 還原後收盤 [96,96,96,96]；`test_no_dividend_unchanged`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作
- [ ] **Step 4:** PASS

### Task 3: 訊號

**Files:**
- Create: `scratch_strategy_a/signals.py`
- Test: `scratch_strategy_a/tests/test_signals.py`

**Interfaces:**
- Consumes: `load_panel` 的寬表
- Produces: `regime(taiex_close: pd.Series) -> pd.Series[bool]`
- Produces: `entry_signals(panel: dict, bench_close: pd.Series, rank_pct=0.10, breakout_days=20) -> pd.DataFrame[bool]`（含流動性、強勢、突破、盤整、帶量；不含大盤濾網，交由 sim 套用）
- Produces: `rs126(close) -> pd.DataFrame`（排序用）

- [ ] **Step 1: 寫失敗測試**：
  - `test_regime_requires_rising_ma60`：上升序列尾端 True；收盤在 60MA 上但 60MA 下彎時 False
  - `test_signal_needs_all_conditions`：合成 30 檔，唯一同時滿足強勢＋突破＋盤整＋帶量者為 True；把其量改為 1.4 倍 → False
  - `test_young_stock_no_signal`：上市 200 日的股票全為 False
  - `test_turnover_floor`：成交金額 4,999 萬 → False
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作（rolling 全部 `shift(1)` 處理「不含當日」）
- [ ] **Step 4:** PASS

### Task 4: 組合模擬

**Files:**
- Create: `scratch_strategy_a/sim.py`
- Test: `scratch_strategy_a/tests/test_sim.py`

**Interfaces:**
- Consumes: `entry_signals`、`regime`、`rs126`、`stock_strategies.risk.stop_pct_from_atr`
- Produces: `simulate(panel, signals, regime, rank, industry: dict, params: dict, start: str, end: str, exit_all_on_bear=False) -> Result`
  - `Result.equity: pd.Series`（每日淨值）、`Result.trades: pd.DataFrame`（stock_id, entry_date, entry_px, exit_date, exit_px, exit_reason, ret_net, hold_days）
  - params 鍵：`be_pct`、`max_pos=5`、`risk_pct=0.02`、`max_w=0.20`、`industry_cap=0.40`、`gap=0.035`、`slip=0.001`、`capital=148863`
- Produces: `simulate_b(bench: pd.DataFrame, regime, start, end, capital=148863) -> Result`、`buy_hold(bench, start, end) -> Result`

- [ ] **Step 1: 寫失敗測試**：
  - `test_gap_up_not_filled`、`test_stop_then_exit_next_open`、`test_breakeven_then_ma60_exit`
  - `test_max_five_positions_ranked_by_rs`、`test_industry_cap_40pct`
  - `test_no_new_entries_in_bear`；`test_exit_all_on_bear_variant`
  - `test_missing_bar_keeps_position`（Review Focus 2）、`test_delisted_forced_exit`（3）
  - `test_min_fee_20`：買 5,000 元 → 手續費 20 元
  - `test_b_switches_next_open`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作逐日迴圈：當日收盤判斷 → 隔日開盤執行；持股遇缺日沿用前值計淨值
- [ ] **Step 4:** PASS

### Task 5: 指標與判定

**Files:**
- Create: `scratch_strategy_a/metrics.py`
- Test: `scratch_strategy_a/tests/test_metrics.py`

**Interfaces:**
- Produces: `metrics(res: Result) -> dict`（cagr, mdd, calmar, exposure, n_trades, avg_ret, winrate, payoff, avg_ex_top3, yearly）
- Produces: `verdict(a_dev, a_hold, b_dev, b_hold, bh_dev, bh_hold) -> tuple[str, list[str]]`（"通過"/"不通過"/"證據不足" 與逐條說明）

- [ ] **Step 1: 寫失敗測試**：`test_mdd_and_calmar`（淨值 [100,120,90,130] → mdd 25%）、`test_avg_ex_top3`、`test_verdict_insufficient_when_under_20_trades`、`test_verdict_fails_on_any_rule`
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作
- [ ] **Step 4:** PASS

### Task 6: 測試組 A1/A2/A3 濾網

**Files:**
- Create: `scratch_strategy_a/filters.py`、在 `fetch_all.py` 加第二階段（流動性前 500 檔（開發期平均成交金額排序）抓 `TaiwanStockFinancialStatements`、`TaiwanStockMonthRevenue`）
- Test: `scratch_strategy_a/tests/test_filters.py`

**Interfaces:**
- Produces: `eps_ttm_positive(fs: pd.DataFrame, dates: pd.DatetimeIndex) -> pd.Series[bool]`、`revenue_accel(rev, dates) -> pd.Series[bool]`、`winrate_ok(px, date) -> bool`（以 `stock_strategies.backtest.backtest` 對截至 date 前一日的資料計算，≥0.52 且樣本 ≥10）
- Produces: `apply_filter(signals: pd.DataFrame, mask: pd.DataFrame) -> pd.DataFrame`

- [ ] **Step 1: 寫失敗測試**：`test_q1_eps_unusable_before_may15`（2024-05-14 用不到 2024Q1，05-15 可用）、`test_q4_available_mar31`、`test_revenue_available_after_10th`、`test_winrate_uses_only_past`（餵入未來暴漲資料不影響結果）
- [ ] **Step 2:** FAIL
- [ ] **Step 3:** 實作
- [ ] **Step 4:** PASS

### Task 7: 執行、凍結、驗證、回報、清除

**Files:**
- Create: `scratch_strategy_a/run.py`

- [ ] **Step 1:** 下載完成檢查：價格與除權息快取檔數 ≥ 範圍檔數 × 98%，缺漏清單印出
- [ ] **Step 2:** 開發期跑 27 組參數 A0，依 Calmar 選定一組並印出，**之後不得再改**
- [ ] **Step 3:** 開發期用選定參數跑 A0、R2、B、0050 持有；前 500 檔跑 A0(500)、A1、A2、A3
- [ ] **Step 4:** 保留驗證期以同樣參數各跑一次
- [ ] **Step 5:** 輸出 `verdict` 與各組指標表、測試組保留結果，在對話中回報（含倖存者偏差等已知限制）
- [ ] **Step 6:** `rm -rf scratch_strategy_a`，移除 `.git/info/exclude` 該行；`git status` 乾淨
