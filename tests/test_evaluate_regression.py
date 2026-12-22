import importlib

import pytest

from tests.conftest import make_price_df
from stock_strategies.notify import format_messages

module = importlib.import_module("stock_strategies.evaluate")


@pytest.mark.parametrize("winrate, expected_score", [(0.0, 0.0), (None, 50.0)])
def test_backtest_score_distinguishes_zero_wins_from_no_samples(monkeypatch, winrate, expected_score):
    monkeypatch.setattr(module, "get_fundamental", lambda _: {"eps": {}, "roe": {}})
    monkeypatch.setattr(module, "get_price_history", lambda *_: make_price_df())
    monkeypatch.setattr(module, "backtest", lambda *_: {"winrate": winrate, "samples": 10 if winrate is not None else 0})
    result = module.evaluate("2330", "test", {"params": {
        "weight_fundamental": 0, "weight_technical": 0, "weight_backtest": 1,
        "use_volume_patterns": False,
    }})
    assert result["signal_score"] == expected_score
    assert result["components"]["backtest_winrate"] == winrate


@pytest.mark.parametrize("winrate, label", [(None, "勝率 N/A"), (0, "勝率 0%")])
def test_notifications_handle_missing_and_zero_winrate(winrate, label):
    stock = {
        "stock_id": "2330", "name": "test", "action": "WATCH", "signal_score": 60,
        "entry_price": 100, "stop_loss_price": 92, "target_price": 110,
        "risk_reward_ratio": 1.25, "position_size_pct": 20,
        "components": {"backtest_winrate": winrate, "backtest_samples": 0},
    }
    assert label in "\n".join(format_messages([stock]))


def test_scheduled_evaluation_skips_stale_stock_before_scoring(monkeypatch):
    from datetime import date

    import pandas as pd

    prices = pd.DataFrame({"date": ["2026-12-03"], "close": [100]})
    monkeypatch.setattr(module, "get_price_history", lambda *_: prices)
    monkeypatch.setattr(module, "fill_today", lambda px, *_: px)      # 證交所也補不到

    def unexpected_fundamental_call(_):
        pytest.fail("stale prices must be rejected before scoring")

    monkeypatch.setattr(module, "get_fundamental", unexpected_fundamental_call)
    result = module.evaluate("2330", "test", expected_date=date(2026, 12, 4))
    assert result["date"] == "2026-12-04"
    assert result["action"] == "SKIP"
    assert result["data_delayed"] is True
    assert "2026-12-03" in result["risk_notes"][0]
    assert "收盤行情尚未更新" in format_messages([result])[0]


def test_official_close_lets_delayed_stock_be_scored(monkeypatch):
    import pandas as pd

    full = make_price_df()
    monkeypatch.setattr(module, "get_price_history", lambda *_: full.iloc[:-1])
    monkeypatch.setattr(module, "fill_today", lambda *_: full)
    monkeypatch.setattr(module, "get_fundamental", lambda _: {"eps": {}, "roe": {}})
    result = module.evaluate("2330", "test", expected_date=pd.Timestamp(full.iloc[-1]["date"]).date())
    assert result["official_fill"] is True and "data_delayed" not in result and "signal_score" in result
