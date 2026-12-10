"""月營收創 12 個月新高標記（本 fork 自訂，只顯示、不影響分數）

研究：research/strategies/revenue-momentum.md（2026-12-10，有效（初步））
規則同 research/backtest_revenue_trust.py 的 revenue_state：
  「最近一次已公布」的單月營收 ≥ 近 12 個月（含當月）最高，且至少有 12 個月資料
公布日保守當作次月 10 日；訊號日當天的判斷只用「公布日早於訊號日」的營收（不偷看）。
"""

import pandas as pd

from .datasources import get_month_revenue


def revenue_high(stock_id: str, as_of: str | None = None) -> dict | None:
    """回傳 {"high": bool, "month": "2026-11", "yoy": 0.35 或 None}；查不到回 None。

    as_of＝訊號日（YYYY-MM-DD）；只用 avail_date < as_of 的營收。None＝今天。
    """
    as_of_ts = pd.Timestamp(as_of) if as_of else pd.Timestamp.today().normalize()
    try:
        df = get_month_revenue(str(stock_id), (as_of_ts - pd.DateOffset(years=3)).strftime("%Y-%m-%d"))
    except Exception:
        return None
    if df is None or df.empty:
        return None
    df = df[df["avail_date"] < as_of_ts]
    if df.empty:
        return None
    rev = df.drop_duplicates("period", keep="last").set_index("period")["revenue"].sort_index().asfreq("MS")
    if len(rev) < 12 or rev.iloc[-12:].isna().any():
        return None
    last = rev.iloc[-1]
    yoy = df.iloc[-1]["yoy"]
    return {"high": bool(last >= rev.iloc[-12:].max()), "month": rev.index[-1].strftime("%Y-%m"),
            "yoy": None if pd.isna(yoy) else float(yoy)}


def revenue_line(info: dict | None) -> str | None:
    """創高才顯示一行；其他情況回 None"""
    if not info or not info.get("high"):
        return None
    m = int(info["month"][5:])
    yoy = f"，年增 {info['yoy']:+.0%}" if info.get("yoy") is not None else ""
    return f"📈 營收創高：{m} 月營收為近 12 個月最高{yoy}（研究追蹤中）"
