import pandas as pd

from stock_strategies.performance_atr import stats, track


def _px(closes):
    d = pd.bdate_range("2026-01-01", periods=len(closes)).strftime("%Y-%m-%d")
    c = pd.Series(closes, dtype=float)
    return pd.DataFrame({"date": d, "open": c, "high": c + 1, "low": c - 1, "close": c})


def test_holding_then_exit():
    closes = [100.0] * 30 + [110, 120, 130, 140, 150] + [100, 99, 98]
    px = _px(closes)
    sig = px["date"].iloc[29]
    t = track(px, sig)
    assert t["entry_open"] == 110 and t["status"] == "已出場"
    assert t["exit_price"] == 99 and t["peak_close"] == 150
    t2 = track(px.iloc[:35], sig)
    assert t2["status"] == "持有中" and t2["last_close"] == 150


def test_not_entered_yet():
    px = _px([100.0] * 30)
    assert track(px, px["date"].iloc[-1]) is None


def test_stats():
    s = stats([{"status": "已出場", "ret_pct": 5}, {"status": "已出場", "ret_pct": -3}, {"status": "持有中", "ret_pct": 2}])
    assert s == {"total": 3, "open": 1, "closed": 2, "winrate": 50, "avg_closed": 1.0, "avg_open": 2.0}


def test_paired_exit_comparison_uses_same_entry_and_cost():
    from stock_strategies.performance_atr import paired_stats

    closes = [100.0] * 30 + [110, 120, 130, 140, 150, 100, 99, 98]
    px = _px(closes)
    signal = px["date"].iloc[29]
    closed = track(px, signal)
    pending = track(px.iloc[:35], signal)

    assert closed["entry_open"] == 110
    assert closed["fixed_exit_price"] == 121
    assert closed["fixed_days"] == 2
    assert closed["fixed_ret_pct"] == round((121 / 110 - 1 - 0.00585) * 100, 2)
    assert closed["ret_pct"] == round((99 / 110 - 1 - 0.00585) * 100, 2)
    assert closed["atr_drawdown_pct"] == -34
    assert closed["fixed_drawdown_pct"] == 0
    comparison = paired_stats([closed, pending, {"status": "已出場", "ret_pct": 2}])
    assert comparison == {
        "count": 1,
        "fixed": {"avg_return": closed["fixed_ret_pct"], "avg_days": 2, "worst_trade_drawdown": 0},
        "atr": {"avg_return": closed["ret_pct"], "avg_days": 7, "worst_trade_drawdown": -34},
    }


def test_update_extends_existing_sheet_and_deduplicates_signals(monkeypatch):
    from unittest.mock import Mock

    from stock_strategies import data, performance_atr

    px = _px([100.0] * 30 + [110, 120, 130, 140, 150, 100, 99, 98])
    existing_sheet = Mock(row_count=1000, col_count=14)
    existing_sheet.col_values.return_value = ["signal_date", "old", "obsolete"]
    signals_sheet = Mock()
    buy = {"date": px["date"].iloc[29], "stock_id": "0050", "action": "BUY", "name": "台灣50"}
    signals_sheet.get_all_records.return_value = [buy, buy, dict(buy, action="WATCH")]
    spreadsheet = Mock()
    spreadsheet.worksheet.side_effect = {"Signals": signals_sheet, "ATRPerformance": existing_sheet}.__getitem__
    prices = Mock(return_value=px)
    monkeypatch.setattr(data, "get_price_history", prices)
    monkeypatch.setattr(performance_atr, "get_gsheet", lambda: spreadsheet)

    result = performance_atr.update_atr_performance()

    assert result["total"] == result["closed"] == 1
    signals_sheet.get_all_records.assert_called_once_with(numericise_ignore=["all"])
    assert prices.call_count == 1
    assert prices.call_args.args[0] == "0050"
    existing_sheet.resize.assert_called_once_with(rows=1000, cols=len(performance_atr.HEADERS))
    existing_sheet.clear.assert_not_called()
    header, tracked, cleared = existing_sheet.update.call_args.kwargs["values"]
    assert tracked[header.index("stock_id")] == "0050"
    assert tracked[header.index("fixed_exit_price")] == 121
    assert not any(cleared)


def test_cap_exit_limits_loss():
    # 進場 110 後跳空跌到 95：上限 -10%（99）當天就以開盤 95 出場；ATR×3 要等隔天開盤（94）
    closes = [100.0] * 30 + [110, 112, 95, 94]
    t = track(_px(closes), _px(closes)["date"].iloc[29])
    assert t["cap_status"] == "已出場" and t["cap_exit_price"] == 95.0 and t["cap_days"] == 3
    assert t["status"] == "已出場" and t["exit_price"] == 94.0 and t["days"] == 4


def test_revenue_split():
    from stock_strategies.performance_atr import revenue_split
    r = revenue_split([{"rev_high": "是", "cap_ret_pct": 4}, {"rev_high": "否", "cap_ret_pct": -2},
                       {"rev_high": "是", "cap_ret_pct": 2}, {"rev_high": "", "cap_ret_pct": 9}])
    assert r == {"high": {"count": 2, "avg": 3.0}, "other": {"count": 1, "avg": -2.0}}
