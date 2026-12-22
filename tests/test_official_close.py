from datetime import date

import pandas as pd

from stock_strategies import official_close as oc

Q = {"open": 1.0, "high": 3.0, "low": 1.0, "close": 2.0, "volume": 1000.0}


def px(day):
    return pd.DataFrame([{"date": pd.Timestamp(day), "stock_id": "1", "volume": 5, "Trading_money": 9, "open": 1.0, "high": 1.0,
                          "low": 1.0, "close": 1.0}])


def setup(monkeypatch):
    monkeypatch.setattr(oc, "quotes", lambda d: {"1": Q})
    monkeypatch.setattr(oc, "is_trading_day", lambda d: True)


def test_fills_only_the_last_missing_day(monkeypatch):
    setup(monkeypatch)
    out = oc.fill_today(px("2026-12-18"), "1", date(2026, 12, 21))        # 週五 → 週一
    assert len(out) == 2 and out.iloc[-1]["close"] == 2 and out["volume"].dtype == "int64"
    assert len(oc.fill_today(px("2026-12-17"), "1", date(2026, 12, 21))) == 1     # 缺兩天不補
    assert len(oc.fill_today(px("2026-12-21"), "1", date(2026, 12, 21))) == 1     # 已經有了
    assert len(oc.fill_today(px("2026-12-18"), "2", date(2026, 12, 21))) == 1     # 查無此股


def test_wrong_date_is_rejected(monkeypatch):
    class R:
        json = staticmethod(lambda: {"date": "20261218", "tables": [{"fields": ["代號"], "data": []}]})
    monkeypatch.setattr(oc.requests, "get", lambda *a, **k: R)
    assert oc._twse(date(2026, 12, 21)) == {} and oc._tpex(date(2026, 12, 21)) == {}
