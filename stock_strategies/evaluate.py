from datetime import datetime
from typing import Optional

import pandas as pd

from .config import CONFIG
from .data import get_fundamental, get_price_history
from .indicators import add_indicators, tech_score_at
from .backtest import backtest
from .notify import md_safe
from .risk import stop_pct_from_atr
from .volume import detect_patterns, verdict as volume_verdict
import json
import pathlib
from .loader import merge_params
from .sector_router import classify_stock_archetype
from .context import build_context
from .factors.registry import compute_all_factors


_MARKET_DF_CACHE: dict = {}


def _market_df():
    """加權指數日 K（回測大盤濾網用），一次執行只抓一次；失敗回 None。"""
    if "df" not in _MARKET_DF_CACHE:
        try:
            from .datasources import get_index_history
            _MARKET_DF_CACHE["df"] = get_index_history("TAIEX")
        except Exception:
            _MARKET_DF_CACHE["df"] = None
    return _MARKET_DF_CACHE["df"]


def evaluate(stock_id: str, name: str, strategy: dict | None = None) -> Optional[dict]:
    """評估一檔股票。若未指定特殊策略，自動依所屬產業套用對應策略檔。"""
    explicit_id = (strategy or {}).get("id", "")
    has_custom_params = bool(strategy and strategy.get("params"))
    params = merge_params(strategy)
    result = {
        "stock_id": stock_id,
        "name": md_safe(name),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "strategy_id": explicit_id or "auto",
        "risk_notes": [],
    }

    try:
        fund = get_fundamental(stock_id)
        px = get_price_history(stock_id, params["backtest_years"])
        strat_name, sector_label, cycle_info = classify_stock_archetype(px, fund, explicit_id)
        if not has_custom_params and explicit_id in ("", "default", "auto"):
            strat_file = pathlib.Path("strategies") / f"{strat_name}.json"
            if strat_file.exists():
                strategy = json.loads(strat_file.read_text())
                strategy["id"] = strat_name
                params = merge_params(strategy)
        result["strategy_id"] = (strategy or {}).get("id", strat_name)
        adj = float(cycle_info.get("threshold_adj", 0.0)) if not has_custom_params else 0.0
        params["min_total_score_for_buy"] = round(params["min_total_score_for_buy"] + adj, 1)
        adj_str = f"{adj:+.0f}分" if adj != 0 else "維持"
        result["risk_notes"].append(
            f"{cycle_info['emoji']} {sector_label}｜{cycle_info['phase']}（買進門檻 {params['min_total_score_for_buy']:.0f} 分 / {adj_str}）"
        )
        eps_vals = list(fund["eps"].values())
        roe_vals = list(fund["roe"].values())
        fund_pass = (
            len(eps_vals) >= 2
            and len(roe_vals) >= 2
            and min(eps_vals) > params["eps_threshold"]
            and min(roe_vals) > params["roe_threshold"]
        )

        if len(px) < 100:
            result["action"] = "SKIP"
            result["risk_notes"].append("價格資料不足")
            return result

        px = add_indicators(px)
        latest = px.iloc[-1]
        # 觀察訊號 B（營收加速＋壓縮突破）：只標記、不影響 BUY 判斷
        try:
            from .signal_b import detect as detect_b
            b = detect_b(stock_id, px)
            if b:
                result["signal_b"] = b
                result["risk_notes"].append(f"{b['label']}（營收 YoY {' → '.join(f'{y:+.0f}%' for y in b['yoy'])}）")
        except Exception:
            pass
        ts = tech_score_at(latest, params)
        bt = backtest(px, params, _market_df())

        if params["use_volume_patterns"]:
            vp = detect_patterns(px)
        else:
            vp = {"patterns": [], "bonus": 0, "details": {}}

        fund_score = 100 if fund_pass else 40
        tech_score = max(0, min(100, ts["score"] + vp["bonus"]))
        winrate = bt.get("winrate")
        bt_score = (winrate if winrate is not None else 0.5) * 100

        wf = params["weight_fundamental"]
        wt = params["weight_technical"]
        wb = params["weight_backtest"]
        # 正規化權重
        wsum = wf + wt + wb
        if wsum > 0:
            wf, wt, wb = wf / wsum, wt / wsum, wb / wsum

        base_score = wf * fund_score + wt * tech_score + wb * bt_score

        # V3.4 多流派因子引擎整合（籌碼 / 營收加速度 / 突破 / 估值）
        v34_factors = params.get("v34_factors")
        v34_weight = float(params.get("v34_weight", 0.0) or 0.0)
        if v34_factors and v34_weight > 0:
            try:
                as_of_str = str(px.index[-1])[:10] if not isinstance(px.index[-1], int) else datetime.now().strftime("%Y-%m-%d")
                f_ctx = build_context(stock_id, as_of_str, lookback_years=3, strict=False)
                f_scores = compute_all_factors(f_ctx, list(v34_factors.keys()), params)
                valid = [(float(f_scores[k]) * 100.0, float(w)) for k, w in v34_factors.items() if f_scores.get(k) is not None]
                if valid and sum(w for _, w in valid) > 0:
                    v34_score = sum(v * w for v, w in valid) / sum(w for _, w in valid)
                    base_score = (1.0 - v34_weight) * base_score + v34_weight * v34_score
                    result["v34_score"] = round(v34_score, 1)
                    result["risk_notes"].append(f"V3.4多因子綜合分: {v34_score:.1f}")
                    if strat_name == "archetype_turnaround":
                        if float(f_scores.get("chips.inst_net_strength") or 0.5) < 0.45 and float(f_scores.get("revenue.mom_turn") or 0.5) < 0.50:
                            base_score -= 8.0
                            result["risk_notes"].append("轉折缺乏法人與營收支撐(扣8分防假突破)")
            except Exception as v_err:
                result["risk_notes"].append(f"V3.4因子略過({type(v_err).__name__})")

        # 防追高濾網：收盤價距離 5 日均線過大扣 6 分
        max_bias = float(params.get("max_ma5_bias_pct", 0.0) or 0.0)
        if max_bias > 0 and len(px) >= 5:
            ma5 = float(px["close"].tail(5).mean())
            if ma5 > 0:
                bias_pct = (float(latest["close"]) / ma5 - 1.0) * 100.0
                if bias_pct > max_bias:
                    base_score -= 6.0
                    result["risk_notes"].append(f"5日線乖離+{bias_pct:.1f}%過熱(扣6分防追高)")

        signal_score = round(max(0.0, min(100.0, base_score)), 1)
        result["effective_buy_threshold"] = float(params["min_total_score_for_buy"])

        fund_gate = (not params["fundamental_pass_required"]) or fund_pass
        if (
            signal_score >= params["min_total_score_for_buy"]
            and fund_gate
            and tech_score >= params["min_tech_score_for_buy"]
        ):
            action = "BUY"
        elif signal_score >= 50:
            action = "WATCH"
        else:
            action = "SKIP"

        # V3.4 BUY 放行濾網：分數過關後，再檢查勝率可信度與短線追高
        chg_5d = (latest["close"] / px.iloc[-6]["close"] - 1) * 100 if len(px) >= 6 else 0
        if action == "BUY":
            min_wr = float(params.get("min_backtest_winrate", 0.52))
            min_n = int(params.get("min_backtest_samples", 20))
            max_chg5 = float(params.get("max_chg_5d_pct", 15.0))
            n_samples = int(bt.get("samples", 0) or 0)
            if winrate is None or n_samples < min_n:
                action = "WATCH"
                result["risk_notes"].append(f"回測僅 {n_samples} 筆（需 ≥{min_n}），勝率不足採信，BUY→WATCH")
                result["blocked_by"] = "回測樣本不足"
            elif winrate < min_wr:
                action = "WATCH"
                result["risk_notes"].append(f"歷史勝率 {winrate*100:.0f}% < {min_wr*100:.0f}%，BUY→WATCH")
                result["blocked_by"] = "回測勝率不足"
            if action == "BUY" and max_chg5 > 0 and chg_5d > max_chg5:
                action = "WATCH"
                result["risk_notes"].append(f"5日漲幅 +{chg_5d:.1f}% > {max_chg5:.0f}%，防隔日追高，BUY→WATCH")
                result["blocked_by"] = "5日漲幅過大"

        entry = float(latest["close"])
        stop_pct = stop_pct_from_atr(latest.get("atr"), entry, params)
        stop_price = round(entry * (1 - stop_pct), 2)
        target_price = round(entry * (1 + params["target_return"]), 2)
        # 風報比只在固定停利模式有意義；移動停利沒有固定目標價
        rr = round(params["target_return"] / stop_pct, 2) if params.get("exit_mode", "trailing") == "fixed" else ""
        # 每筆最多虧總資金 2%：部位 = 2% ÷ 停損幅度（上限 20%）。ATR 停損已依波動率調整部位
        position_pct = min(2.0 / (stop_pct * 100) * 100, 20.0)
        # 波動率倉位縮放：近 20 日年化波動超過目標值時，部位按比例縮小（最低縮到 1/4）
        ann_vol = None
        target_vol = float(params.get("target_annual_vol", 0.35) or 0.0)
        rets = px["close"].astype(float).pct_change().dropna().tail(20)
        if len(rets) >= 10:
            ann_vol = float(rets.std() * (252 ** 0.5))
        # 固定停損時才另外依波動率縮部位；ATR 停損已讓高波動股停損變寬、部位變小，避免重複打折
        if ann_vol is not None and target_vol > 0 and params.get("stop_mode", "atr") != "atr":
            if ann_vol > target_vol:
                scale = max(0.25, target_vol / ann_vol)
                result["risk_notes"].append(
                    f"年化波動 {ann_vol*100:.0f}% > {target_vol*100:.0f}%，部位縮為 {scale*100:.0f}%（{position_pct:.1f}%→{position_pct*scale:.1f}%）"
                )
                position_pct *= scale
        if params.get("exit_mode", "trailing") == "trailing":
            from .loader import ma_label
            exit_txt = f"漲 +{float(params.get('breakeven_trigger_pct', 0.06))*100:.0f}% 後保本、{ma_label(params)}停利"
        else:
            exit_txt = f"停利 +{params['target_return']*100:.0f}%"
        entry_rule = (
            f"明日以開盤價進場，停損 -{stop_pct*100:.1f}% / {exit_txt}（下方參考價為今日收盤）"
        )

        if bt.get("samples", 0) < 8:
            result["risk_notes"].append(f"回測樣本僅 {bt.get('samples', 0)} 次，統計弱")
        if not fund_pass:
            result["risk_notes"].append("基本面未過門檻")
        if winrate is not None and winrate < 0.5:
            result["risk_notes"].append(f"歷史勝率 {winrate*100:.0f}% 低於五成")
        if pd.notna(latest.get("bb_upper")) and latest["close"] > latest["bb_upper"]:
            result["risk_notes"].append("已突破布林上軌，追高風險")
        if "放量滯漲" in vp["patterns"]:
            result["risk_notes"].append("偵測到放量滯漲，高檔爆量疑似出貨")

        chg_20d = (latest["close"] / px.iloc[-21]["close"] - 1) * 100 if len(px) >= 21 else 0
        vol_5 = px["volume"].iloc[-5:].mean()
        vol_20 = px["volume"].iloc[-20:].mean()
        vol_ratio = vol_5 / vol_20 if vol_20 > 0 else 1
        high_252 = px["high"].iloc[-252:].max() if len(px) >= 252 else px["high"].max()
        low_252 = px["low"].iloc[-252:].min() if len(px) >= 252 else px["low"].min()
        pct_from_high = (latest["close"] / high_252 - 1) * 100
        above_ma20 = latest["close"] > latest["ma20"] if pd.notna(latest["ma20"]) else False
        above_ma60 = latest["close"] > latest["ma60"] if pd.notna(latest["ma60"]) else False

        result.update({
            "action": action,
            "signal_score": signal_score,
            "components": {
                "fundamental_pass": fund_pass,
                "eps_min": min(eps_vals) if eps_vals else None,
                "roe_min": min(roe_vals) if roe_vals else None,
                "tech_score": tech_score,
                "tech_signals": ts["signals"],
                "backtest_winrate": winrate,
                "backtest_samples": bt.get("samples", 0),
                "volume_patterns": vp["patterns"],
                "volume_details": vp["details"],
                "volume_bonus": vp["bonus"],
                "volume_verdict": volume_verdict(vp["patterns"]),
            },
            "trend": {
                "chg_5d": round(chg_5d, 2),
                "chg_20d": round(chg_20d, 2),
                "vol_ratio": round(vol_ratio, 2),
                "pct_from_high": round(pct_from_high, 1),
                "above_ma20": bool(above_ma20),
                "above_ma60": bool(above_ma60),
            },
            "entry_price": entry,
            "bar_date": str(px["date"].iloc[-1])[:10] if "date" in px.columns else "",
            "stop_loss_price": stop_price,
            "stop_loss_pct": round(stop_pct * 100, 1),
            "target_price": target_price,
            "risk_reward_ratio": rr,
            "position_size_pct": round(position_pct, 1),
            "volatility_ann": round(ann_vol, 3) if ann_vol is not None else None,
            "entry_rule": entry_rule,
            "exit_mode": params.get("exit_mode", "trailing"),
        })
        return result

    except Exception as e:
        result["action"] = "ERROR"
        result["error_type"] = type(e).__name__
        result["risk_notes"].append(f"錯誤({type(e).__name__}): {str(e)[:80]}")
        return result
