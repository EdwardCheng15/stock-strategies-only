"""帶 parquet 快取 + 限流退避的 FinMind 取數層。

設計：一檔一 dataset 一 parquet（全歷史，不依日期切檔），讀取時記憶體過濾。
所有新 loader 一律呼叫 fetch_finmind_cached；回測逐日推進時命中快取、不重打 API。
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .config import (
    CACHE_FRESH_DAYS,
    FINMIND_CACHE_DIR,
    FINMIND_URL,
    FINMIND_MIN_INTERVAL,
    RATE_LIMIT_BACKOFF_BASE,
    RATE_LIMIT_MAX_RETRIES,
)


class FinMindRateLimitError(RuntimeError):
    """FinMind 限流且退避重試耗盡。由上層 loader 接住回中性結果。"""


def _cache_dir() -> Path:
    # 每次讀 env：測試會用 monkeypatch 改 FINMIND_CACHE_DIR
    return Path(os.environ.get("FINMIND_CACHE_DIR", FINMIND_CACHE_DIR))


def cache_path(dataset: str, data_id: str) -> Path:
    safe_id = data_id or "_ALL_"
    return _cache_dir() / f"{dataset}__{safe_id}.parquet"


def _meta_path(dataset: str, data_id: str) -> Path:
    return cache_path(dataset, data_id).with_suffix(".meta.json")


def prune_stale_cache(max_age_days: int = 90) -> int:
    """刪除超過 max_age_days 未更新（以檔案修改時間判斷）的 parquet 與其 sidecar meta。
    回傳刪除的 parquet 數。用於清掉不再追蹤的冷門標的，避免快取無限膨脹。"""
    root = _cache_dir()
    if not root.exists():
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for p in root.glob("*.parquet"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                meta = p.with_suffix(".meta.json")
                if meta.exists():
                    meta.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def clear_cache(dataset: str | None = None, data_id: str | None = None) -> int:
    """刪除符合條件的快取檔（含 sidecar meta），回傳刪除的 parquet 數。"""
    root = _cache_dir()
    if not root.exists():
        return 0
    if dataset and data_id:
        pattern = f"{dataset}__{data_id}.parquet"
    elif dataset:
        pattern = f"{dataset}__*.parquet"
    else:
        pattern = "*.parquet"
    removed = 0
    for p in root.glob(pattern):
        p.unlink()
        meta = p.with_suffix(".meta.json")
        if meta.exists():
            meta.unlink()
        removed += 1
    return removed


_last_request_monotonic = 0.0


def _throttle() -> None:
    """全域最小間隔節流，避免瞬間爆量。"""
    global _last_request_monotonic
    now = time.monotonic()
    wait = FINMIND_MIN_INTERVAL - (now - _last_request_monotonic)
    if wait > 0:
        time.sleep(wait)
    _last_request_monotonic = time.monotonic()


def _is_rate_limited(resp) -> bool:
    if resp.status_code in (402, 429):
        return True
    try:
        body = resp.json()
    except Exception:
        return False
    return (
        isinstance(body, dict)
        and body.get("status") not in (200, None)
        and "request" in str(body.get("msg", "")).lower()
    )


def _rate_limited_get(params: dict, timeout: int, max_retries: int) -> dict:
    """打 FinMind，處理限流（402/429/body status!=200 含 'request'）：
    指數退避重試，耗盡 raise FinMindRateLimitError。回傳已解析的 json dict。"""
    attempt = 0
    while True:
        _throttle()
        resp = requests.get(FINMIND_URL, params=params, timeout=timeout)
        if _is_rate_limited(resp):
            if attempt >= max_retries:
                raise FinMindRateLimitError(
                    f"FinMind 限流重試 {attempt} 次仍失敗: {params.get('dataset')}"
                )
            backoff = min(RATE_LIMIT_BACKOFF_BASE * (2 ** attempt), 120)
            time.sleep(backoff)
            attempt += 1
            continue
        resp.raise_for_status()
        return resp.json()


def _freq_of(dataset: str) -> str:
    if dataset in ("TaiwanStockFinancialStatements", "TaiwanStockBalanceSheet"):
        return "quarterly"          # 季報才更新，max_date 是季末日，不可當每日判過期
    if dataset == "TaiwanStockMonthRevenue":
        return "monthly"
    if dataset == "TaiwanStockShareholding":
        return "weekly"
    if dataset == "TaiwanStockInfo":
        return "static"
    return "daily"


def _read_cache(dataset: str, data_id: str) -> pd.DataFrame | None:
    p = cache_path(dataset, data_id)
    if not p.exists():
        return None
    try:
        return _dedupe_rows(pd.read_parquet(p))
    except Exception:
        # 損毀 → 刪檔重抓
        p.unlink(missing_ok=True)
        _meta_path(dataset, data_id).unlink(missing_ok=True)
        return None


def _write_cache(dataset: str, data_id: str, df: pd.DataFrame) -> None:
    p = cache_path(dataset, data_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    meta = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "min_date": str(df["date"].min()) if "date" in df and len(df) else None,
        "max_date": str(df["date"].max()) if "date" in df and len(df) else None,
        "rows": int(len(df)),
    }
    _meta_path(dataset, data_id).write_text(json.dumps(meta))


def _is_fresh(dataset: str, data_id: str, fresh_days: int | None,
              today: pd.Timestamp | None = None) -> bool:
    mp = _meta_path(dataset, data_id)
    if not mp.exists():
        return False
    try:
        meta = json.loads(mp.read_text())
        max_date = pd.to_datetime(meta.get("max_date"))
    except Exception:
        return False
    if pd.isna(max_date):
        return False
    # 一律用台灣時間判斷（GitHub Actions 主機是 UTC）
    now = today if today is not None else pd.Timestamp.now(tz="Asia/Taipei").tz_localize(None)
    if fresh_days is None and _freq_of(dataset) == "daily":
        return _daily_is_fresh(max_date, meta.get("fetched_at"), now)
    days = fresh_days if fresh_days is not None else CACHE_FRESH_DAYS[_freq_of(dataset)]
    today = now.normalize()
    # 用「工作日」數判斷新鮮度：週五抓的快取週一檢查＝1 個交易日(<=daily門檻1)，視為新鮮，
    # 不會因週末把整批資料判過期而觸發大量增量抓取（省 FinMind 額度）。
    gap = int(np.busday_count(max_date.normalize().date(), today.date()))
    return gap <= days


DAILY_READY_HOUR = 15        # 台灣時間 15:00 後才期待 FinMind 有當天日 K
DAILY_RETRY_MINUTES = 60     # 只差當天這根還沒出來時，距上次抓取未滿 60 分鐘不重抓（省額度）


def _daily_is_fresh(max_date: pd.Timestamp, fetched_at: str | None, now: pd.Timestamp) -> bool:
    """日頻資料：看「資料日期」是否已到最近一個應有資料的交易日，而不是看「今天抓過沒」。

    - 平日 15:00 後 → 應有今天的日 K；之前 → 應有前一個交易日
    - 只差今天這根（FinMind 還沒更新）時，60 分鐘內不重抓，避免同一天反覆打 API
    （國定假日無法判斷，最多每小時多抓一次）
    """
    d = now.date()
    if np.is_busday(d) and now.hour >= DAILY_READY_HOUR:
        expected = d
    else:
        expected = np.busday_offset(d, -1, roll="forward").astype("datetime64[D]").item()
    md = max_date.normalize().date()
    if md >= expected:
        return True
    prev = np.busday_offset(expected, -1, roll="backward").astype("datetime64[D]").item()
    if md >= prev and fetched_at:
        try:
            fetched = pd.Timestamp(fetched_at)  # 以 UTC 儲存
            fetched = (fetched if fetched.tzinfo else fetched.tz_localize("UTC")).tz_convert("Asia/Taipei").tz_localize(None)
            if pd.Timedelta(0) <= now - fetched < pd.Timedelta(minutes=DAILY_RETRY_MINUTES):
                return True
        except Exception:
            pass
    return False


def _dedupe_rows(df: pd.DataFrame) -> pd.DataFrame:
    """增量合併後去重。
    先移除完全相同的列；再以「日期 + 文字欄（stock_id/type/name…）」為鍵，同鍵保留最新抓到的那列。
    盤中先抓到當天未收盤的 K 棒、收盤後再抓一次時，兩列數字不同但日期相同，
    只做全欄位去重會留下重複日期，後續 reindex 會整批失敗。"""
    df = df.drop_duplicates()
    if "date" not in df.columns or df.empty:
        return df
    # 鍵 = 日期 + 所有「非數字」欄位（文字欄的 dtype 名稱在各 pandas 版本不同：object / string / str，
    # 所以用排除數字與日期的方式判斷，不比對型別名稱）
    from pandas.api.types import is_bool_dtype, is_datetime64_any_dtype, is_numeric_dtype
    keys = ["date"] + [c for c in df.columns
                       if c != "date" and not (is_numeric_dtype(df[c]) or is_bool_dtype(df[c])
                                               or is_datetime64_any_dtype(df[c]))]
    return df.drop_duplicates(subset=keys, keep="last")


def _api_to_df(payload: dict) -> pd.DataFrame:
    df = pd.DataFrame(payload.get("data", []))
    if not df.empty and "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
    return df


def fetch_finmind_cached(
    dataset: str,
    data_id: str,
    start_date: str,
    end_date: str | None = None,
    *,
    fresh_days: int | None = None,
    force_refresh: bool = False,
    timeout: int = 30,
    max_retries: int = RATE_LIMIT_MAX_RETRIES,
) -> pd.DataFrame:
    """帶 parquet 快取 + 限流退避的 FinMind 取數。

    - 命中新鮮快取 → 直接回（不打 API）
    - 過期 → 增量抓 max_date 之後並合併去重
    - 冷啟動 → 全抓並寫快取
    回傳已正規化 date（datetime64）、升冪排序、去重後的 DataFrame；
    最後依 [start_date, end_date] 切片（end_date 杜絕抓進未來）。
    """
    cached = None if force_refresh else _read_cache(dataset, data_id)

    if cached is not None and not force_refresh and _is_fresh(dataset, data_id, fresh_days):
        df = cached
    else:
        params = {
            "dataset": dataset,
            "data_id": data_id,
            "start_date": start_date,
            "token": os.environ.get("FINMIND_TOKEN", ""),
        }
        # 增量：有舊快取（已含早期全歷史）則只抓 max_date-7d 之後，concat 去重補上新資料。
        # 不可用 min(start_date, inc_start)：當 start_date 早於 cache 時會退回全量重抓，增量失效。
        if cached is not None and len(cached) and "date" in cached.columns:
            inc_start = (cached["date"].max() - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
            params["start_date"] = inc_start
        try:
            payload = _rate_limited_get(params, timeout=timeout, max_retries=1 if cached is not None else max_retries)
            fresh = _api_to_df(payload)
        except FinMindRateLimitError:
            if cached is not None and len(cached):
                return _slice_dates(cached, start_date, end_date)
            raise
        if cached is not None and len(cached):
            df = pd.concat([cached, fresh], ignore_index=True)
            # 全欄位去重：移除增量 overlap 的完全重複列。不可用 subset=["date"] 去重——
            # long-format（財報多 type、法人多 name）同一 date 有多列，會被誤砍成一列（根因A）。
            df = _dedupe_rows(df)
        else:
            df = fresh
        df = df.reset_index(drop=True)
        if len(df):
            _write_cache(dataset, data_id, df)

    return _slice_dates(df, start_date, end_date)


def _slice_dates(df: pd.DataFrame, start_date: str, end_date: str | None) -> pd.DataFrame:
    """依 [start_date, end_date] 切片並依日期排序（end_date 杜絕抓進未來）。"""
    if "date" in df.columns and len(df):
        df = df[df["date"] >= pd.to_datetime(start_date)]
        if end_date:
            df = df[df["date"] <= pd.to_datetime(end_date)]
        df = df.sort_values("date").reset_index(drop=True)
    return df
