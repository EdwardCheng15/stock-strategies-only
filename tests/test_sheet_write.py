from stock_strategies import sheet


class FakeWS:
    def __init__(self):
        self.calls = []
        self.row_count, self.col_count = 3000, 10

    def clear(self):
        self.calls.append("clear")

    def update(self, values, range_name=None, **kw):
        self.calls.append(("update", len(values)))

    def resize(self, rows=None, cols=None):
        self.calls.append(("resize", rows, cols))

    def append_row(self, *a, **k):
        self.calls.append("append_row")

    def append_rows(self, *a, **k):
        self.calls.append("append_rows")


class FakeSheet:
    def __init__(self, ws):
        self.ws = ws

    def worksheet(self, name):
        return self.ws


def test_write_performance_single_update_no_clear(monkeypatch):
    ws = FakeWS()
    monkeypatch.setattr(sheet, "get_gsheet", lambda: FakeSheet(ws))
    sheet.write_performance([{"signal_date": "2026-12-09", "stock_id": "3163"}] * 5)
    assert "clear" not in ws.calls and "append_rows" not in ws.calls
    ups = [c for c in ws.calls if isinstance(c, tuple) and c[0] == "update"]
    assert ups == [("update", 6)]  # 表頭 + 5 列，一次寫入
    assert ws.calls.index(ups[0]) < max(i for i, c in enumerate(ws.calls) if isinstance(c, tuple) and c[0] == "resize")
