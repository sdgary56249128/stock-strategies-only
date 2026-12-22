"""FinMind 還沒更新時，用證交所／櫃買中心的當日收盤行情補最後一天（本 fork 自訂，2026-12-22）

只補「最近一筆剛好是前一個交易日」的股票，缺更多天就不補；只加在記憶體裡，不寫進 FinMind 快取。
開高低收跟 FinMind 相同；成交量的統計範圍略有不同，通常多幾個百分點。
"""

from datetime import date, timedelta
from functools import lru_cache

import pandas as pd
import requests

from .trading_calendar import is_trading_day

HEADERS = {"User-Agent": "Mozilla/5.0"}


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _rows(table: dict, names: dict[str, str]) -> dict[str, dict]:
    idx = {k: table["fields"].index(f) for k, f in names.items()}
    out = {}
    for r in table.get("data") or []:
        q = {k: _num(r[i]) for k, i in idx.items() if k != "code"}
        if all(q.get(k) for k in ("open", "high", "low", "close", "volume")):
            out[str(r[idx["code"]]).strip()] = q
    return out


def _twse(d: date) -> dict[str, dict]:
    r = requests.get("https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX", headers=HEADERS, timeout=30,
                     params={"date": f"{d:%Y%m%d}", "type": "ALLBUT0999", "response": "json"})
    j = r.json()
    if j.get("date") != f"{d:%Y%m%d}":
        return {}
    for t in j.get("tables", []):
        if "證券代號" in (t.get("fields") or []):
            return _rows(t, {"code": "證券代號", "open": "開盤價", "high": "最高價", "low": "最低價", "close": "收盤價", "volume": "成交股數"})
    return {}


def _tpex(d: date) -> dict[str, dict]:
    r = requests.get("https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes", headers=HEADERS, timeout=30,
                     params={"date": f"{d:%Y/%m/%d}", "response": "json"})
    j = r.json()
    if j.get("date") != f"{d:%Y%m%d}" or not j.get("tables"):
        return {}
    return _rows(j["tables"][0], {"code": "代號", "open": "開盤", "high": "最高", "low": "最低", "close": "收盤", "volume": "成交股數"})


@lru_cache(maxsize=4)
def quotes(d: date) -> dict[str, dict]:
    out = {}
    for f in (_tpex, _twse):
        try:
            out |= f(d)
        except Exception as e:
            print(f"⚠️ {f.__name__[1:].upper()} 當日行情抓不到：{type(e).__name__}")
    return out


def _only_last_day_missing(latest: date, expected: date) -> bool:
    d = latest + timedelta(days=1)
    while d < expected:
        if d.weekday() < 5 and is_trading_day(d) is not False:
            return False
        d += timedelta(days=1)
    return latest < expected


def fill_today(px: pd.DataFrame, stock_id: str, expected: date) -> pd.DataFrame:
    """補得到就回傳多一列的新表，否則原樣回傳"""
    if px.empty or not _only_last_day_missing(pd.Timestamp(px.iloc[-1]["date"]).date(), expected):
        return px
    q = quotes(expected).get(str(stock_id))
    if not q:
        return px
    row = {c: None for c in px.columns} | {"date": pd.Timestamp(expected), "stock_id": str(stock_id)} | q
    new = pd.DataFrame([row])
    for c in px.columns:
        if new[c].isna().all():
            new[c] = pd.Series([float("nan")])
    new["volume"] = new["volume"].astype("int64")
    return pd.concat([px, new[px.columns]], ignore_index=True)
