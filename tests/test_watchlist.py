from stock_strategies import dashboard, etf_info, sheet, watch_view


class FakeSheet:
    rows = [{"stock_id": i, "name": n, "category": "", "enabled": e} for i, n, e in
            [("2330", "台積電", "TRUE"), ("0050", "元大台灣50", "TRUE"), ("878", "國泰", "TRUE"), ("00631L", "正2", "TRUE"),
             ("tsla", "特斯拉", "TRUE"), ("2303", "聯電", "FALSE"), ("", "", "TRUE")]]

    def worksheet(self, _):
        return self

    def get_all_records(self, numericise_ignore):
        assert numericise_ignore == ["all"]
        return self.rows


def test_only_tw_stocks_are_scored(monkeypatch):
    monkeypatch.setattr(sheet, "get_gsheet", FakeSheet)
    assert [r["stock_id"] for r in sheet.read_watchlist()] == ["2330"]
    assert [r["stock_id"] for r in sheet.read_watchlist(every=True)] == ["2330", "0050", "00878", "00631L", "TSLA"]


def test_watch_page_shows_etf_and_us(monkeypatch):
    monkeypatch.setattr(sheet, "get_gsheet", FakeSheet)
    monkeypatch.setattr(watch_view, "read_latest_signals", lambda limit: [{"date": "2026-12-22", "stock_id": 2330, "action": "BUY"}])
    monkeypatch.setattr(etf_info, "fetch_quotes", lambda codes: {c: {"price": 1.0, "day_pct": 0.0} for c in codes})
    monkeypatch.setattr(dashboard, "official", lambda d: {})
    monkeypatch.setattr(watch_view, "fetch_closes", lambda s: [("2026-12-21", 100.0), ("2026-12-22", 110.0)])
    monkeypatch.setattr(watch_view, "load", lambda *a: {"positions": [{"symbol": "TSLA"}]})
    rows = {r["code"]: r for r in watch_view.collect()["rows"]}
    assert rows["2330"]["action"] == "BUY" and rows["00878"]["market"] == "台股ETF" and rows["00878"]["price"] == 1.0
    assert rows["TSLA"]["currency"] == "USD" and round(rows["TSLA"]["day_pct"], 4) == 0.1 and rows["TSLA"]["mine"]


def test_alert_gaps():
    p = lambda s, n, c="TWD": {"symbol": s, "name": n, "currency": c}
    h = {"positions": [p("1111.TW", "甲"), p("2222.TW", "乙"), p("2222.TW", "乙"), p("0050.TW", "五十"), p("AAA", "丙", "USD")]}
    c = {"rules": [{"symbol": s, "name": n} for s, n in [("1111.TW", "甲"), ("3333.TW", "丁"), ("^TWII", "大盤")]]}
    assert dashboard.alert_gaps(h, c) == {"no_rule": ["乙", "丙"], "stale": ["丁"]}


def test_quote_timeout_uses_official_close(monkeypatch):
    def boom(codes):
        raise TimeoutError
    monkeypatch.setattr(etf_info, "fetch_quotes", boom)
    monkeypatch.setattr(dashboard, "trading_day_before", lambda d: "2026-12-22" if d.day != 22 else "2026-12-21")
    monkeypatch.setattr(dashboard, "official", lambda d: {"2330": {"close": 110.0 if d == "2026-12-22" else 100.0}})
    q = watch_view.tw_quotes(["2330", "9999"])
    assert list(q) == ["2330"] and q["2330"]["price"] == 110.0 and round(q["2330"]["day_pct"], 4) == 0.1
