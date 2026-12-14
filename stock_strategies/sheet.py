import os
import json

import gspread
from google.oauth2.service_account import Credentials


def normalize_stock_id(v) -> str:
    """Google Sheets 會把 0050 讀成數字 50；補回前導 0（台股代號至少 4 碼）。"""
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if s.isdigit() and len(s) < 4:
        s = s.zfill(4)
    return s


def get_records(ws) -> list[dict]:
    """get_all_records，但 stock_id 欄保留原字串（不轉數字），避免 0050 / 00919 前導 0 消失。"""
    headers = ws.row_values(1)
    ignore = [i + 1 for i, h in enumerate(headers) if str(h).strip() == "stock_id"]
    rows = ws.get_all_records(numericise_ignore=ignore) if ignore else ws.get_all_records()
    for r in rows:
        if "stock_id" in r:
            r["stock_id"] = normalize_stock_id(r["stock_id"])
    return rows


def get_gsheet():
    creds_json = os.environ["GOOGLE_CREDS_JSON"]
    creds_dict = json.loads(creds_json)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    gc = gspread.authorize(creds)
    return gc.open_by_key(os.environ["GOOGLE_SHEET_ID"])


def read_watchlist() -> list[dict]:
    """從 Google Sheet Watchlist 分頁讀股票清單"""
    sh = get_gsheet()
    ws = sh.worksheet("Watchlist")
    rows = get_records(ws)
    enabled = [
        r for r in rows
        if str(r.get("enabled", "")).upper() in ("TRUE", "1", "YES")
    ]
    return enabled


def append_signals(signals: list[dict]):
    """把結果寫回 Signals 分頁"""
    if not signals:
        return
    sh = get_gsheet()
    try:
        ws = sh.worksheet("Signals")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="Signals", rows=1000, cols=20)
        ws.append_row([
            "date", "stock_id", "name", "action", "signal_score",
            "entry_price", "stop_loss_price", "target_price",
            "rr_ratio", "position_pct", "winrate", "samples",
            "tech_signals", "risk_notes"
        ])

    rows = []
    for s in signals:
        c = s.get("components", {})
        rows.append([
            s.get("date", ""),
            s.get("stock_id", ""),
            s.get("name", ""),
            s.get("action", ""),
            s.get("signal_score", ""),
            s.get("entry_price", ""),
            s.get("stop_loss_price", ""),
            s.get("target_price", ""),
            s.get("risk_reward_ratio", ""),
            s.get("position_size_pct", ""),
            c.get("backtest_winrate", ""),
            c.get("backtest_samples", ""),
            ", ".join(c.get("tech_signals", [])),
            " / ".join(s.get("risk_notes", [])),
        ])
    ws.append_rows(rows)


def _ensure_watchlist_headers(ws) -> list[str]:
    """讀第一列 headers，沒 headers 就建好 stock_id/name/enabled 三欄。"""
    values = ws.get_all_values()
    if not values:
        headers = ["stock_id", "name", "enabled"]
        ws.append_row(headers)
        return headers
    headers = [h.strip() for h in values[0]]
    if "stock_id" not in headers or "enabled" not in headers:
        # 既有 sheet 有資料但 schema 不符，謹慎處理 — 不擅自改 headers
        return headers
    return headers


def add_to_watchlist(stock_id: str, name: str = "") -> dict:
    """加一檔到 Watchlist 分頁。

    若該 stock_id 已存在但 enabled=FALSE → 直接改回 TRUE（重啟用）
    若已存在且 enabled=TRUE → 不重複加，回傳 status='exists'
    若不存在 → append 新 row（enabled=TRUE）
    """
    sh = get_gsheet()
    ws = sh.worksheet("Watchlist")
    headers = _ensure_watchlist_headers(ws)

    sid_col = headers.index("stock_id") + 1  # gspread 是 1-based
    name_col = headers.index("name") + 1 if "name" in headers else None
    en_col = headers.index("enabled") + 1

    rows = get_records(ws)
    for i, r in enumerate(rows, start=2):  # row 1 是 header
        if str(r.get("stock_id", "")).strip() == str(stock_id).strip():
            current = str(r.get("enabled", "")).upper()
            if current in ("TRUE", "1", "YES"):
                return {
                    "status": "exists",
                    "stock_id": stock_id,
                    "name": r.get("name", name),
                }
            ws.update_cell(i, en_col, "TRUE")
            return {
                "status": "reenabled",
                "stock_id": stock_id,
                "name": r.get("name", name),
            }

    # 不存在 → append
    new_row = [""] * len(headers)
    new_row[sid_col - 1] = str(stock_id)
    if name_col is not None:
        new_row[name_col - 1] = name
    new_row[en_col - 1] = "TRUE"
    ws.append_row(new_row)
    return {"status": "added", "stock_id": stock_id, "name": name}


def remove_from_watchlist(stock_id: str) -> dict:
    """把 Watchlist 該 stock_id 的 enabled 改成 FALSE（軟刪除，保留歷史）"""
    sh = get_gsheet()
    ws = sh.worksheet("Watchlist")
    headers = _ensure_watchlist_headers(ws)
    if "enabled" not in headers:
        return {"status": "no_enabled_column"}
    en_col = headers.index("enabled") + 1

    rows = get_records(ws)
    for i, r in enumerate(rows, start=2):
        if str(r.get("stock_id", "")).strip() == str(stock_id).strip():
            ws.update_cell(i, en_col, "FALSE")
            return {"status": "disabled", "stock_id": stock_id}
    return {"status": "not_found", "stock_id": stock_id}


def read_latest_signals(limit: int = 50) -> list[dict]:
    """從 Signals 分頁讀最近 N 筆紀錄（依 row 順序，最後 N 筆）。

    若該分頁不存在 → 回空 list（代表還沒跑過）
    """
    sh = get_gsheet()
    try:
        ws = sh.worksheet("Signals")
    except gspread.WorksheetNotFound:
        return []
    rows = get_records(ws)
    if not rows:
        return []
    return rows[-limit:][::-1]  # 最新的在最前面


PERFORMANCE_HEADERS = [
    "signal_date", "stock_id", "name", "kind", "block_reason", "premarket",
    "score", "tech_score", "bt_winrate", "rules",
    "entry_close", "gap_cap", "entry_date", "entry_open", "stop_pct",
    "exit_date", "exit_price", "exit_reason", "ret_net", "alpha_exit", "hold_days", "status",
    "t5_date", "t5_close", "t5_ret", "alpha_t5",
    "t10_date", "t10_close", "t10_ret",
    "t20_date", "t20_close", "t20_ret", "alpha_t20",
    "open_px", "open_check", "open_vol_ratio", "px_0930", "fade_0930", "taiex_open_pct", "night_pct",
]
# kind：BUY = 系統發出的買進訊號；BLOCKED = 原本達到 BUY 但被濾網擋下（block_reason 說明原因），
#       一樣用相同規則追蹤，用來檢驗每條濾網是幫你避開虧損還是讓你錯過獲利。
#       BASELINE = 月線基準（剛站上上揚月線就買，不看評分），用來檢驗評分有沒有贏過簡單規則。
#       WATCH = 每天 WATCH 分數前 6 名（不含被擋下者），用來檢驗 BUY 的篩選條件有沒有加分。
# premarket：隔天盤前確認的結果（確認 / 暫緩：原因）。alpha_*：同期間減去 0050 報酬（百分點）。


def read_performance() -> list[dict]:
    """讀取 Performance 分頁的所有追蹤紀錄（若尚未建立則回空 list）"""
    sh = get_gsheet()
    try:
        ws = sh.worksheet("Performance")
    except gspread.WorksheetNotFound:
        return []
    return get_records(ws)


def write_performance(records: list[dict]):
    """整張 Performance 分頁一次覆寫：先確保格子夠大 → 單一 update 寫入表頭＋全部紀錄 → 再裁掉多餘的列。

    不先 clear：若寫入中途失敗，舊資料仍在，不會只剩表頭（之後盤後讀到空表會把歷史整個洗掉）。"""
    sh = get_gsheet()
    values = [PERFORMANCE_HEADERS] + [[r.get(h, "") for h in PERFORMANCE_HEADERS] for r in records]
    n_rows, n_cols = len(values), len(PERFORMANCE_HEADERS)
    try:
        ws = sh.worksheet("Performance")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title="Performance", rows=max(2000, n_rows + 100), cols=n_cols)
    if ws.row_count < n_rows or ws.col_count < n_cols:
        ws.resize(rows=max(ws.row_count, n_rows), cols=max(ws.col_count, n_cols))
    ws.update(values, "A1")
    ws.resize(rows=n_rows, cols=max(ws.col_count, n_cols))  # 裁掉舊的多餘列
