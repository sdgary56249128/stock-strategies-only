import pandas as pd

from stock_strategies import revenue_view
from stock_strategies.revenue_view import revenue_high, revenue_line


def _rev(values, start="2025-01-01"):
    period = pd.date_range(start, periods=len(values), freq="MS")
    return pd.DataFrame({"period": period, "avail_date": period + pd.offsets.MonthEnd(0) + pd.Timedelta(days=10),
                         "revenue": values, "yoy": [None] * (len(values) - 1) + [0.3]})


def test_high_and_no_lookahead(monkeypatch):
    df = _rev([100] * 12 + [150])          # 2026-01 營收 150，2026-02-10 公布
    monkeypatch.setattr(revenue_view, "get_month_revenue", lambda *a, **k: df)
    assert revenue_high("2330", "2026-02-11") == {"high": True, "month": "2026-01", "yoy": 0.3}
    # 公布日當天（含）以前只能看到 2025-12 的資料
    assert revenue_high("2330", "2026-02-10")["month"] == "2025-12"


def test_not_high_and_line(monkeypatch):
    df = _rev([100] * 6 + [200] + [100] * 6)
    monkeypatch.setattr(revenue_view, "get_month_revenue", lambda *a, **k: df)
    info = revenue_high("2330", "2026-03-01")
    assert info["high"] is False and revenue_line(info) is None
    assert "1 月營收為近 12 個月最高" in revenue_line({"high": True, "month": "2026-01", "yoy": 0.3})
