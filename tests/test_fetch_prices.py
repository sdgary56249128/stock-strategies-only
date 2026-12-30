"""Yahoo 缺最近幾天、證交所即時報價逾時的情況（2026-12-23 實際發生）"""

from datetime import datetime

import pytest

from stock_strategies import dashboard as db, etf_info

IDX = [("2026-12-18", 38437.0), ("2026-12-21", 39520.0), ("2026-12-22", 38667.0)]
OFFICIAL = {"2026-12-21": {"0050": {"close": 93.1}}, "2026-12-22": {"0050": {"close": 90.4}}}


def boom(*a):
    raise TimeoutError


@pytest.fixture
def at(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 23, 10, 47, tzinfo=tz)
    monkeypatch.setattr(db, "datetime", Clock)
    monkeypatch.setattr(db, "fetch_closes", lambda s: [("2026-12-17", 1.0), ("2026-12-18", 90.0)])
    monkeypatch.setattr(db, "index_rows", lambda d: IDX)
    monkeypatch.setattr(db, "official", lambda d: OFFICIAL.get(d, {}))
    monkeypatch.setattr(db, "fetch_mis", boom)
    return monkeypatch


def test_quote_timeout_falls_back_to_official_close(at):
    closes, bad = db.fetch_prices([db.INDEX, "0050.TW"])
    assert closes["0050.TW"][-2:] == [("2026-12-21", 93.1), ("2026-12-22", 90.4)] and closes[db.INDEX][-1] == IDX[-1] and bad == []


def test_everything_down_is_reported_as_missing(at):
    at.setattr(db, "index_rows", boom)
    at.setattr(db, "official", lambda d: {})
    assert db.fetch_prices([db.INDEX, "0050.TW"])[1] == [db.INDEX, "0050.TW"]


def test_quotes_fill_the_right_day_and_gap(at):
    at.setattr(db, "fetch_mis", lambda s: {"0050": {"day": "2026-12-23", "prev": 90.4, "last": 88.0}})
    closes, bad = db.fetch_prices([db.INDEX, "0050.TW"])
    assert closes["0050.TW"][-2:] == [("2026-12-21", 93.1), ("2026-12-22", 90.4)] and bad == []


def test_previous_trading_day_skips_weekend_and_holiday():
    assert db.trading_day_before(datetime(2026, 12, 28).date()) == "2026-12-24"


def test_before_close_live_quotes_are_not_needed(at):
    """盤中只用前一個收盤：官方收盤表齊了就不查常逾時的即時報價（2026-12-30 盤中連續失敗 12 次）"""
    asked = []
    at.setattr(db, "fetch_mis", lambda s: asked.append(s) or {})
    closes, bad = db.fetch_prices([db.INDEX, "0050.TW"])
    assert asked == [] and bad == [] and closes["0050.TW"][-1] == ("2026-12-22", 90.4)


@pytest.mark.parametrize("hour, table, want", [
    (10, {"2026-12-22": 110.0, "2026-12-21": 100.0}, ("2026-12-22", 110.0)),                      # 盤中：前一天
    (14, {"2026-12-22": 110.0, "2026-12-21": 100.0}, ("2026-12-22", 110.0)),                      # 收盤後、當天的表還沒公布
    (16, {"2026-12-23": 121.0, "2026-12-22": 110.0, "2026-12-21": 100.0}, ("2026-12-23", 121.0)),  # 當天的表已公布
])
def test_quotes_say_which_day_they_are(monkeypatch, hour, table, want):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 23, hour, 0, tzinfo=tz)
    monkeypatch.setattr(etf_info, "datetime", Clock)
    monkeypatch.setattr(etf_info, "fetch_quotes", boom)
    monkeypatch.setattr(db, "official", lambda d: {"1101": {"close": table[d]}} if d in table else {})
    q = etf_info.tw_quotes(["1101"])["1101"]
    assert (q["date"], q["price"]) == want and round(q["day_pct"], 4) == 0.1


def test_retry_waits_between_tries(monkeypatch):
    slept = []
    monkeypatch.setattr(db, "RETRY_WAITS", (5, 20))
    monkeypatch.setattr(db.time, "sleep", slept.append)
    assert db.retry(boom, "x") == "x" and slept == [0, 5, 20]
