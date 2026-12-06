import pandas as pd
from stock_strategies import market


def test_market_state_bullish(monkeypatch):
    # 造一段站上 20 日線的指數
    n = 40
    dates = pd.bdate_range("2024-01-01", periods=n)
    close = [17000 + i * 10 for i in range(n)]  # 持續上升 → 站上月線
    idx = pd.DataFrame({"date": dates, "open": close, "high": close,
                        "low": close, "close": close})
    monkeypatch.setattr(market, "get_index_history", lambda *a, **k: idx.copy())
    state = market.get_market_state(ma_period=20)
    assert state["bullish"] is True
    assert state["close"] == close[-1]


def test_market_state_handles_empty(monkeypatch):
    monkeypatch.setattr(market, "get_index_history", lambda *a, **k: pd.DataFrame())
    state = market.get_market_state()
    assert state["bullish"] is True   # 資料不足 → 不套濾鏡（沿用原行為）


def test_scheduled_market_filter_downgrades_when_index_is_stale(monkeypatch):
    dates = pd.bdate_range("2026-11-01", periods=23)
    idx = pd.DataFrame({"date": dates, "close": range(100, 123)})
    monkeypatch.setattr(market, "get_index_history", lambda *_: idx)
    expected_date = (dates[-1] + pd.offsets.BDay()).date()
    state = market.get_market_state(expected_date=expected_date)
    results = [{"action": "BUY"}]
    assert market.apply_market_filter(results, state) == 1
    assert results[0]["action"] == "WATCH"
    assert "加權指數收盤資料" in results[0]["risk_notes"][0]
    assert market.get_market_state(expected_date=dates[-1].date())["bullish"] is True
