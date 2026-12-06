from datetime import date

from stock_strategies import trading_calendar as tc


class _Resp:
    def __init__(self, dates):
        self._dates = dates

    def json(self):
        return {"data": [{"date": d} for d in self._dates]}


def _fake_get(dates):
    return lambda *a, **k: _Resp(dates)


def test_weekend_is_closed_without_api(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("should not call API on weekends")
    monkeypatch.setattr(tc.requests, "get", boom)
    assert tc.is_trading_day(date(2026, 11, 1)) is False


def test_holiday_and_trading_day(monkeypatch):
    monkeypatch.setattr(tc.requests, "get", _fake_get(["2026-10-08", "2026-10-12", "2026-12-31"]))
    assert tc.is_trading_day(date(2026, 10, 9)) is False
    assert tc.is_trading_day(date(2026, 10, 12)) is True


def test_unpublished_calendar_is_unknown(monkeypatch):
    monkeypatch.setattr(tc.requests, "get", _fake_get(["2026-12-31"]))
    assert tc.is_trading_day(date(2027, 6, 1)) is None


def test_api_error_does_not_skip(monkeypatch):
    def boom(*a, **k):
        raise OSError("network down")
    monkeypatch.setattr(tc.requests, "get", boom)
    monkeypatch.setattr(tc, "taipei_today", lambda: date(2026, 11, 2))
    monkeypatch.delenv("FORCE_RUN", raising=False)
    assert tc.should_skip() is False


def test_force_run(monkeypatch):
    monkeypatch.setenv("FORCE_RUN", "1")
    monkeypatch.setattr(tc, "taipei_today", lambda: date(2026, 11, 1))
    assert tc.should_skip() is False


def test_dedupe_daily_keeps_latest_row():
    import pandas as pd
    from stock_strategies.cache import _dedupe_daily
    df = pd.DataFrame({"date": pd.to_datetime(["2026-11-13", "2026-11-13", "2026-11-16"]),
                       "Trading_Volume": [100, 120, 90]})
    out = _dedupe_daily("TaiwanStockPrice", df)
    assert out["Trading_Volume"].tolist() == [120, 90]
    assert len(_dedupe_daily("TaiwanStockInstitutionalInvestorsBuySell", df)) == 3


def test_wait_for_today_prices_times_out_without_an_extra_sleep(monkeypatch):
    from unittest.mock import Mock

    expected = date(2026, 12, 4)
    probe = Mock(side_effect=lambda _, probe: probe == "2330")
    sleep = Mock()
    monkeypatch.setattr(tc, "price_ready", probe)
    monkeypatch.setattr("time.sleep", sleep)

    assert tc.wait_for_today_prices(5, expected_date=expected) is False
    assert [c.args for c in probe.call_args_list] == [(expected,)] * 4
    assert [c.kwargs["probe"] for c in probe.call_args_list] == ["2330", "TAIEX"] * 2
    sleep.assert_called_once_with(300)
