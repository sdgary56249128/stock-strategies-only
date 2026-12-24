from datetime import date, datetime

import pytest

from stock_strategies import dashboard as db
from stock_strategies import etf_info as ei
from stock_strategies import etf_sitca as sitca
from stock_strategies import watch_view


def test_quote_hides_intraday_price():
    m = {"day": "2026-12-22", "prev": 100.0, "last": 90.0}
    assert ei.quote(m, datetime(2026, 12, 22, 11, 0)) == {"price": 100.0, "day_pct": None}
    assert ei.quote(m, datetime(2026, 12, 22, 14, 0))["day_pct"] == pytest.approx(-.1)


def test_summary_uses_adjusted_prices_and_trailing_dividends():
    rows = [("2025-12-20", 100.0, 90.0), ("2025-12-31", 100.0, 95.0), ("2026-12-21", 110.0, 110.0)]
    s = ei.summarize(rows, [("2025-06-01", 9.0), ("2026-06-01", 5.5)], {"price": 121.0, "day_pct": .1}, date(2026, 12, 22))
    r = dict(s["returns"])
    assert r["今年"] == pytest.approx(121 / 95 - 1) and r["1 年"] == pytest.approx(121 / 90 - 1)
    assert s["yield"] == pytest.approx(5.5 / 121) and s["div_count"] == 1


def test_failure_leaves_blanks_and_keeps_878(monkeypatch):
    def boom(*a):
        raise RuntimeError
    monkeypatch.setattr(ei, "fetch_quotes", boom)
    monkeypatch.setattr(db, "official", lambda d: {})                 # 連官方收盤也抓不到
    monkeypatch.setattr(ei, "fetch_etf", boom)
    monkeypatch.setattr(ei.etf_sitca, "holdings", lambda: None)
    f = {"fund": "0050", "name": "x", "holdings": [{"code": "2330"}], "count": 1}
    out = ei.add_info([f], [], date(2026, 12, 22))
    assert [x["fund"] for x in out] == list(ei.NAMES) and all(x["info"] is None for x in out)
    assert out[1]["holdings"][0]["price"] is None


def test_no_quote_does_not_guess_day_change():
    s = ei.summarize([("2026-12-18", 90.0, 90.0), ("2026-12-22", 90.45, 90.45)], [], None, date(2026, 12, 22))
    assert s["day_pct"] is None


def test_mis_skips_unknown_codes(monkeypatch):
    class R:
        raise_for_status = staticmethod(lambda: None)
        json = staticmethod(lambda: {"msgArray": [{"c": "", "z": "-"}, {"c": "2330", "d": "20261222", "y": "100", "z": "90"}]})
    monkeypatch.setattr(db.requests, "get", lambda *a, **k: R)
    assert db.fetch_mis(["2330.TW", "2330.TWO"]) == {"2330": {"day": "2026-12-22", "prev": 100.0, "last": 90.0}}


def test_sitca_parse_and_merge():
    tr = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
    page = (tr("國泰甲ETF基金", "1", "國內上市", "2330", "台積電", "1", "50") + tr("國泰台灣ESG永續高股息ETF基金(配息)", "1", "國內上市", "2891", "中信金", "1", "9.98")
            + tr("2", "國內上櫃", "5347", "世界", "1", "8") + tr("國泰乙基金", "1", "國內上市", "2454", "聯發科", "1", "7"))
    rows = sitca.parse(page)
    assert [(r["code"], r["weight"]) for r in rows] == [("2891", 9.98), ("5347", 8.0)]
    m = sitca.merge(("2026-11-30", rows[:1]), ("2026-09-30", rows))
    assert m["date"] == "2026-11-30" and m["holdings"][1]["asof"] == "2026-09-30" and len(m["holdings"]) == 2


def test_watch_uses_latest_signal_day():
    s = [{"date": "2026-12-21", "stock_id": 50, "action": "BUY", "signal_score": 70}, {"date": "2026-12-18", "stock_id": 2330, "action": "BUY"}]
    r = watch_view.build([{"stock_id": 50, "name": "a"}, {"stock_id": 2330, "name": "b"}], s, {"2330": {"price": 1.0, "day_pct": 0.0}}, {"2330"})
    assert r["rows"][0]["action"] == "BUY" and r["rows"][0]["price"] is None
    assert r["rows"][1]["action"] is None and r["rows"][1]["mine"]


def test_etf_quotes_fall_back_to_official_close(monkeypatch):
    def boom(*a):
        raise TimeoutError
    monkeypatch.setattr(ei, "fetch_quotes", boom)
    monkeypatch.setattr(ei, "fetch_etf", boom)
    monkeypatch.setattr(ei.etf_sitca, "holdings", lambda: None)
    monkeypatch.setattr(db, "trading_day_before", lambda d: "2026-12-22" if d.day != 22 else "2026-12-21")
    monkeypatch.setattr(db, "official", lambda d: {"1101": {"close": 110.0 if d == "2026-12-22" else 100.0}})
    out = ei.add_info([{"fund": "0050", "holdings": [{"code": "1101", "name": "甲", "weight": 1.0}]}], [], ei.date(2026, 12, 23))
    h = next(f for f in out if f["fund"] == "0050")["holdings"][0]
    assert h["price"] == 110.0 and round(h["day_pct"], 4) == 0.1
