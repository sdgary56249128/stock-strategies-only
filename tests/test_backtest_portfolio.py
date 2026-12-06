import pandas as pd
import pytest

from research.backtest_portfolio import (
    COST,
    Rules,
    Signal,
    cli,
    load_signals,
    metrics,
    plan_exit,
    run,
    schedule_orders,
    simulate,
)


def _bars(sessions, prices=100):
    return pd.DataFrame({"open": prices, "high": prices, "low": prices, "close": prices, "atr": 10},
                        index=sessions)


def test_orders_ranked_and_missing_next_open_does_not_defer():
    days = pd.bdate_range("2026-01-05", periods=4)
    prices = {"A": _bars(days), "B": _bars(days), "C": _bars(days.delete(1))}
    signals = pd.DataFrame({"date": [days[0]] * 3, "stock_id": ["A", "C", "B"],
                            "signal_score": [65, 99, 70]})
    orders, unfilled = schedule_orders(signals, days, prices)
    assert orders == {days[1]: [Signal("B", 70), Signal("A", 65)]}
    assert unfilled == 1


def test_limits_and_confidence_gate_apply_before_opening_positions():
    days = pd.bdate_range("2026-01-05", periods=3)
    prices = {sid: _bars(days) for sid in "ABCD"}
    orders = {
        days[0]: [Signal("A", 95, 0), Signal("B", 90, 8), Signal("C", 85, 10), Signal("D", 80, 9)],
        days[1]: [Signal("B", 90, 8), Signal("C", 85, 10)],
    }
    categories = {"A": "1", "B": "1", "C": "1", "D": "2"}
    rule = Rules("fixed", max_positions=3, max_exposure=0.60, max_per_category=1, min_samples=8)
    curve = simulate(days, prices, orders, rule, 0.20, categories)

    assert curve["entries"].tolist() == [2, 0, 0]
    assert curve["positions"].tolist() == [2, 2, 2]
    assert curve["nav"].iloc[-1] == pytest.approx(1 - 0.4 * COST)
    assert metrics(curve)["drawdown"] == pytest.approx(-0.4 * COST)


def test_sale_proceeds_become_spendable_next_session():
    days = pd.bdate_range("2026-01-05", periods=3)
    prices = {"A": _bars(days, [100, 110, 110]), "B": _bars(days)}
    orders = {days[0]: [Signal("A", 70)], days[1]: [Signal("B", 70)], days[2]: [Signal("B", 70)]}
    curve = simulate(days, prices, orders, Rules("fixed"), 1, {})
    assert curve["entries"].tolist() == [1, 0, 1]
    assert curve["exits"].tolist() == [0, 1, 0]
    assert (curve["cash"] >= 0).all()


def test_atr_close_exit_and_hard_stop_gap_use_actual_open():
    days = pd.bdate_range("2026-01-05", periods=5)
    prices = _bars(days, [100, 100, 125, 95, 90])
    prices["atr"] = 5
    assert plan_exit(prices, days[1], 100, "atr") == (days[4], 90)
    assert plan_exit(prices, days[1], 100, "atr_hard") == (days[4], 90)
    prices.at[days[3], "low"] = 90
    assert plan_exit(prices, days[1], 100, "atr_hard") == (days[3], 92)


def test_offline_cli_reads_formal_signal_and_keeps_leading_zero(tmp_path, capsys):
    days = pd.bdate_range("2026-01-05", periods=25)
    prices = _bars(days)
    prices.index.name = "date"
    for sid in ["TAIEX", "0050"]:
        prices.reset_index().to_parquet(tmp_path / f"{sid}.parquet")
    signals = tmp_path / "signals.csv"
    signals.write_text(
        "date,stock_id,action,signal_score,samples\n"
        "2026-01-23,0050,BUY,70,8\n2026-01-23,0050,BUY,75,10\n"
        "2026-01-26,8888,WATCH,60,0\n",
        encoding="utf-8",
    )
    categories = tmp_path / "watchlist.csv"
    categories.write_text("stock_id,category\n0050,ETF\n", encoding="utf-8")

    assert load_signals(signals, require_samples=True)[["stock_id", "samples"]].values.tolist() == [["0050", 10]]
    run(cli().parse_args([
        "--prices", str(tmp_path), "--signals", str(signals), "--categories", str(categories),
        "--start", "2026-01-20", "--min-samples", "8",
    ]))
    report = capsys.readouterr().out
    assert "正式 Signals CSV" in report
    assert "族群上限 2 檔" in report
    assert "E 固定出場／至少 8 筆樣本" in report
    assert "TAIEX 價格指數基準" in report


def test_snapshot_can_be_extended_with_existing_cache(tmp_path):
    from research.backtest_portfolio import load_symbol

    days = pd.bdate_range("2026-01-05", periods=3)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    _bars(days[:2], [100, 101]).reset_index(names="date").to_parquet(snapshot / "0050.parquet")
    _bars(days[1:], [102, 103]).reset_index(names="date").to_parquet(cache / "TaiwanStockPrice__0050.parquet")
    assert load_symbol(snapshot, cache, "0050")["close"].tolist() == [100, 102, 103]
