"""ATR×3 移動停損平行追蹤（本 fork 自訂，research/strategies/atr-trailing-exit.md）

對 Signals 分頁裡每一筆 BUY，假設「隔天開盤買、ATR×3 移動停損出場」，
用相同的訊號、進場價與成本模擬固定停利停損，結果寫到 ATRPerformance 分頁。

規則同 research/backtest_exits.py 的 B：
  初始停損 = 進場價 − 3×ATR(14)（訊號日）
  之後停損 = max(停損, 進場後最高收盤 − 3×當日 ATR)，只上移
  收盤跌破停損 → 隔天開盤賣出；成本 0.585% 計入報酬

2026-12-10 起另外平行追蹤（research/strategies/atr-trailing-exit.md「加停損上限」）：
  cap_*：同一筆 ATR×3，但加固定停損上限 -10%（盤中觸價就出場，跳空低開以開盤價計）
  rev_high：訊號日「最近一次已公布月營收創 12 個月新高」（research/strategies/revenue-momentum.md）
"""

import gspread
import pandas as pd

from .backtest import fixed_exit
from .config import CONFIG
from .indicators import add_indicators
from .sheet import get_gsheet

SHEET = "ATRPerformance"
MULT = 3
CAP = 0.10              # ATR×3＋停損上限 -10%
COST = 0.00585
HEADERS = ["signal_date", "stock_id", "name", "entry_date", "entry_open", "peak_close", "stop",
           "last_date", "last_close", "status", "exit_date", "exit_price", "ret_pct", "days",
           "atr_drawdown_pct", "fixed_status", "fixed_exit_date", "fixed_exit_price", "fixed_ret_pct",
           "fixed_days", "fixed_drawdown_pct",
           "cap_status", "cap_exit_date", "cap_exit_price", "cap_ret_pct", "cap_days", "rev_high"]


def _prepare(px: pd.DataFrame) -> pd.DataFrame:
    df = px.assign(date=pd.to_datetime(px["date"]).dt.strftime("%Y-%m-%d"))
    df = df.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    return add_indicators(df)


def _trade_drawdown(entry: float, closes: pd.Series, final_price: float) -> float:
    prices = pd.Series([entry, *closes, final_price], dtype=float)
    return round(float((prices / prices.cummax() - 1).min() * 100), 2)


def _net_return(entry: float, exit_price: float) -> float:
    return round((exit_price / entry - 1 - COST) * 100, 2)


def _track(df: pd.DataFrame, signal_date: str, mult: float) -> dict | None:
    signal_rows = df.index[df["date"] == signal_date]
    if not len(signal_rows) or signal_rows[0] + 1 >= len(df):
        return None
    i0 = signal_rows[0] + 1
    entry = float(df.at[i0, "open"])
    if pd.isna(entry) or entry <= 0:
        return None
    atr = float(df.at[i0 - 1, "atr"])
    if pd.isna(atr):
        return {"entry_date": df.at[i0, "date"], "entry_open": round(entry, 2),
                "status": "ATR 資料不足", "fixed_status": "缺少共同樣本"}
    stop = entry - mult * atr
    peak = entry
    out = {"entry_date": df.at[i0, "date"], "entry_open": round(entry, 2)}
    out.update(_track_fixed(df.iloc[i0:], entry))
    out.update(_track_cap(df, i0, entry, stop, mult, CAP))
    for j in range(i0, len(df)):
        c = float(df.at[j, "close"])
        if c < stop:
            if j + 1 < len(df):
                px_out = float(df.at[j + 1, "open"])
                return {**out, "peak_close": round(peak, 2), "stop": round(stop, 2),
                        "last_date": df.at[j + 1, "date"], "last_close": round(float(df.at[j + 1, "close"]), 2),
                        "status": "已出場", "exit_date": df.at[j + 1, "date"], "exit_price": round(px_out, 2),
                        "ret_pct": _net_return(entry, px_out), "days": j + 2 - i0,
                        "atr_drawdown_pct": _trade_drawdown(entry, df["close"].iloc[i0 : j + 1], px_out)}
            return {**out, "peak_close": round(peak, 2), "stop": round(stop, 2),
                    "last_date": df.at[j, "date"], "last_close": round(c, 2), "status": "明日開盤出場",
                    "exit_date": "", "exit_price": "",
                    "ret_pct": _net_return(entry, c), "days": j + 1 - i0,
                    "atr_drawdown_pct": _trade_drawdown(entry, df["close"].iloc[i0:j], c)}
        peak = max(peak, c)
        stop = max(stop, peak - mult * float(df.at[j, "atr"]))
    last = df.iloc[-1]
    return {**out, "peak_close": round(peak, 2), "stop": round(stop, 2),
            "last_date": last["date"], "last_close": round(float(last["close"]), 2), "status": "持有中",
            "exit_date": "", "exit_price": "",
            "ret_pct": _net_return(entry, float(last["close"])), "days": len(df) - i0,
            "atr_drawdown_pct": _trade_drawdown(entry, df["close"].iloc[i0:-1], float(last["close"]))}


def _track_cap(df: pd.DataFrame, i0: int, entry: float, stop: float, mult: float, cap: float) -> dict:
    """ATR 移動停損＋固定停損上限（同 research/backtest_exits.py 的 G）"""
    floor = entry * (1 - cap)
    peak = entry
    for j in range(i0, len(df)):
        o, lo, c = float(df.at[j, "open"]), float(df.at[j, "low"]), float(df.at[j, "close"])
        if lo <= floor:
            px_out = min(o, floor)
            return {"cap_status": "已出場", "cap_exit_date": df.at[j, "date"], "cap_exit_price": round(px_out, 2),
                    "cap_ret_pct": _net_return(entry, px_out), "cap_days": j + 1 - i0}
        if c < stop:
            if j + 1 < len(df):
                px_out = float(df.at[j + 1, "open"])
                return {"cap_status": "已出場", "cap_exit_date": df.at[j + 1, "date"],
                        "cap_exit_price": round(px_out, 2), "cap_ret_pct": _net_return(entry, px_out),
                        "cap_days": j + 2 - i0}
            return {"cap_status": "明日開盤出場", "cap_ret_pct": _net_return(entry, c), "cap_days": j + 1 - i0}
        peak = max(peak, c)
        stop = max(stop, peak - mult * float(df.at[j, "atr"]))
    return {"cap_status": "持有中", "cap_ret_pct": _net_return(entry, float(df.iloc[-1]["close"])),
            "cap_days": len(df) - i0}


def _track_fixed(prices: pd.DataFrame, entry: float) -> dict:
    outcome = fixed_exit(prices, entry, CONFIG["target_return"], CONFIG["stop_loss"], CONFIG["hold_days"])
    if outcome is None:
        offset = len(prices) - 1
        price = float(prices.iloc[-1]["close"])
        out = {"fixed_status": "持有中"}
    else:
        offset, price = outcome
        out = {"fixed_status": "已出場", "fixed_exit_date": prices.iloc[offset]["date"],
               "fixed_exit_price": round(price, 2)}
    return {**out, "fixed_ret_pct": _net_return(entry, price), "fixed_days": offset + 1,
            "fixed_drawdown_pct": _trade_drawdown(entry, prices["close"].iloc[:offset], price)}


def track(px: pd.DataFrame, signal_date: str, mult: float = MULT) -> dict | None:
    """以同一筆 BUY 模擬固定停利停損和 ATR 移動停損。"""
    return _track(_prepare(px), signal_date, mult) if not px.empty else None


def read_atr_performance() -> list[dict]:
    try:
        return get_gsheet().worksheet(SHEET).get_all_records()
    except gspread.WorksheetNotFound:
        return []


def update_atr_performance() -> dict:
    """依 Signals 的 BUY 重算兩種出場追蹤；回傳 ATR 統計。"""
    from .data import get_price_history
    from .revenue_view import revenue_high

    sh = get_gsheet()
    buys = {}
    for r in sh.worksheet("Signals").get_all_records(numericise_ignore=["all"]):
        if str(r.get("action")).upper() == "BUY":
            buys[(str(r["date"]), str(r["stock_id"]))] = r.get("name", "")
    records, px_cache = [], {}
    for (d, sid), name in sorted(buys.items()):
        if sid not in px_cache:
            # BUY 已依日期排序，第一次遇到各股時即取得該股最早訊號。
            years = max(2, (pd.Timestamp.today() - pd.Timestamp(d)).days // 365 + 1)
            prices = get_price_history(sid, years)
            px_cache[sid] = _prepare(prices) if not prices.empty else prices
        t = _track(px_cache[sid], d, MULT) if not px_cache[sid].empty else None
        rh = revenue_high(sid, d)
        rec = {"signal_date": d, "stock_id": sid, "name": name,
               "status": "等待進場", "fixed_status": "等待進場", "cap_status": "等待進場",
               "rev_high": "" if rh is None else "是" if rh["high"] else "否"}
        records.append({**rec, **(t or {})})
    try:
        ws = sh.worksheet(SHEET)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=SHEET, rows=max(2000, len(records) + 500), cols=len(HEADERS))
    rows = [HEADERS] + [[r.get(h, "") for h in HEADERS] for r in records]
    # 同一次更新覆蓋舊尾列，避免更新失敗時留下已清空的分頁。
    old_rows = len(ws.col_values(1))
    rows.extend([[""] * len(HEADERS) for _ in range(max(0, old_rows - len(rows)))])
    if len(rows) > ws.row_count or len(HEADERS) > ws.col_count:
        ws.resize(rows=max(len(rows), ws.row_count), cols=max(len(HEADERS), ws.col_count))
    ws.update(range_name="A1", values=rows)
    return {**stats(records), "cap": stats(records, "cap_"), "rev": revenue_split(records)}


def stats(records: list[dict], prefix: str = "") -> dict:
    """prefix=""：ATR×3；"cap_"：ATR×3＋上限 -10%；"fixed_"：固定停利停損"""
    st, rk = f"{prefix}status", f"{prefix}ret_pct"
    closed = [float(r[rk]) for r in records if r.get(st) == "已出場" and r.get(rk, "") != ""]
    opened = [float(r[rk]) for r in records if r.get(st) in ("持有中", "明日開盤出場") and r.get(rk, "") != ""]
    return {
        "total": len(records), "open": len(opened), "closed": len(closed),
        "winrate": round(sum(x > 0 for x in closed) / len(closed) * 100) if closed else None,
        "avg_closed": round(sum(closed) / len(closed), 2) if closed else None,
        "avg_open": round(sum(opened) / len(opened), 2) if opened else None,
    }


def revenue_split(records: list[dict]) -> dict:
    """營收創高／沒有 兩組，用 ATR×3＋上限的報酬（已出場用出場報酬，持有中用目前報酬）"""
    out = {}
    for key, flag in (("high", "是"), ("other", "否")):
        rets = [float(r["cap_ret_pct"]) for r in records
                if r.get("rev_high") == flag and r.get("cap_ret_pct", "") != ""]
        out[key] = {"count": len(rets), "avg": round(sum(rets) / len(rets), 2) if rets else None}
    return out


def paired_stats(records: list[dict]) -> dict:
    """在兩種規則都出場的同一批訊號上比較。"""
    paired = [r for r in records if r.get("status") == r.get("fixed_status") == "已出場"]
    if not paired:
        return {"count": 0}

    result = {"count": len(paired)}
    for label, prefix in (("atr", ""), ("fixed", "fixed_")):
        returns = [float(r[f"{prefix}ret_pct"]) for r in paired]
        days = [float(r[f"{prefix}days"]) for r in paired]
        result[label] = {
            "avg_return": round(sum(returns) / len(paired), 2),
            "avg_days": round(sum(days) / len(paired), 1),
            "worst_trade_drawdown": min(float(r[f"{label}_drawdown_pct"]) for r in paired),
        }
    return result
