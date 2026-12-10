"""水位已滿時，盤前清單不能再用「🟢 可執行 BUY」標題，避免誤以為可以買。"""
from stock_strategies.premarket_confirm import format_final_list


def _buy(sid, alloc):
    return {"stock_id": sid, "name": sid, "action": "BUY", "signal_score": 65, "winrate": 0.56,
            "entry_price": 100, "stop_loss_price": 90, "allocated_size_pct": alloc}


def _render(buys):
    confirmed = {"buys": buys, "downgraded": [], "watches": [], "header_notes": []}
    return format_final_list(confirmed, "2026-12-09", None, {"level": "normal"})


def test_all_full_uses_reference_header():
    msg = _render([_buy("3163", 0), _buy("4979", 0)])
    assert "可執行 BUY" not in msg
    assert "符合條件（水位已滿，僅供參考）" in msg
    assert "3163" in msg and "4979" in msg


def test_mixed_splits_sections():
    msg = _render([_buy("8069", 10.0), _buy("3443", 0)])
    buy_part, ref_part = msg.split("符合條件（水位已滿，僅供參考）")
    assert "可執行 BUY" in buy_part and "8069" in buy_part and "3443" not in buy_part
    assert "3443" in ref_part


def test_normal_case_unchanged():
    msg = _render([_buy("8069", 10.0)])
    assert "可執行 BUY" in msg and "水位已滿" not in msg
