import numpy as np
import pandas as pd
import pytest

from research import backtest_rotation_pit as pit
from stock_strategies.performance_atr import COST

DAYS = pd.to_datetime(["2026-01-12", "2026-02-12", "2026-03-12"])


def test_dividend_split_and_capital_reduction_become_returns():
    close = pd.DataFrame({"1101": [100.0, 95.0, 95.0], "2202": [100.0, 10.0, 10.0]}, index=DAYS)
    adj = pit.adjusted(close, [(pd.Timestamp("2026-02-01"), "1101", 100 / 95), (pd.Timestamp("2026-02-01"), "2202", 10.0)])
    assert adj["1101"].pct_change().iloc[1] == pytest.approx(0) and adj["2202"].pct_change().iloc[1] == pytest.approx(0)


def test_vanished_stock_is_counted_and_bounded():
    adj = pd.DataFrame({"1101": [100.0, np.nan, np.nan], "2202": [100.0, np.nan, 80.0]}, index=DAYS)
    plans = [{"股票池平均": ["1101", "2202"]}, {}]
    same, gone = pit.run(plans, list(DAYS[:2]), adj, "股票池平均", 0)
    lost, _ = pit.run(plans, list(DAYS[:2]), adj, "股票池平均", -1)
    assert gone == 1 and same.iloc[0] == pytest.approx((1 - COST / 2) * .9 - 1) and lost.iloc[0] == pytest.approx((1 - COST / 2) * .4 - 1)


def test_more_trials_lower_the_confidence():
    r = pd.Series(np.tile([.03, -.01, .02, -.015, .01], 24))
    a, b = pit.deflated(r, 5, .1), pit.deflated(r, 200, .1)
    assert 0 < b < a < 1


def test_roc_dates():
    assert pit.day("105年01月06日") == pit.day("105/01/06") == pd.Timestamp(2016, 1, 6)
