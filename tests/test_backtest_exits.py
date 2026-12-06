import importlib

import pandas as pd
import pytest

from stock_strategies.backtest import backtest, fixed_exit


@pytest.mark.parametrize(("highs", "lows", "expected_return"), [
    ({61: 110}, {}, 0.10),
    ({62: 110}, {63: 92}, 0.10),
    ({62: 110}, {62: 92}, -0.08),
])
def test_backtest_settles_first_touch_including_entry_day(monkeypatch, highs, lows, expected_return):
    module = importlib.import_module("stock_strategies.backtest")
    monkeypatch.setattr(module, "tech_score_at", lambda *_: {"score": 60})
    # 60 is the only signal with a complete 20-session window.
    prices = pd.DataFrame(100.0, index=range(81), columns=["open", "high", "low", "close"])
    for offset, high in highs.items():
        prices.loc[offset, "high"] = high
    for offset, low in lows.items():
        prices.loc[offset, "low"] = low

    result = backtest(prices)
    assert result == {"samples": 1, "winrate": float(expected_return > 0), "avg_return": expected_return}


@pytest.mark.parametrize(("opening", "price"), [(115, 115), (85, 85)])
def test_fixed_exit_honors_gap_before_intraday_touches(opening, price):
    prices = pd.DataFrame({"open": [100, opening], "high": [100, 115],
                           "low": [100, 85], "close": [100, 100]})
    assert fixed_exit(prices, 100, 0.10, 0.08, 20) == (1, price)


def test_fixed_exit_waits_for_last_session_without_a_touch():
    prices = pd.DataFrame({"open": [100, 100], "high": [103, 104],
                           "low": [98, 97], "close": [101, 102]})
    assert fixed_exit(prices, 100, 0.10, 0.08, 3) is None
    assert fixed_exit(prices, 100, 0.10, 0.08, 2) == (1, 102)
