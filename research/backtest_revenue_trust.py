"""月營收動能、投信連續買超回測（研究用，不影響每天選股）

uv run --with tabulate python research/backtest_revenue_trust.py

兩種看法：
1. 事件研究：訊號出現後隔天開盤買，持有 5／20／60 個交易日，跟「同一天整個股票池平均」比的超額報酬
2. 當加分項目：現行近似 BUY（技術分 ≥ 60＋站上月線）裡，有／沒有這個條件的交易，出場用 ATR×3＋上限 -10%

避免偷看未來：
- 月營收：FinMind 的 date 是營收月份的下個月 1 日，實際公布期限是下個月 10 日 → 一律當作 10 日收盤後才知道
- 投信：當天收盤後才知道，隔天開盤進場
防過度最佳化：2015～2020 訓練、2021～2026 驗證，兩段都好才算數。
資料：未還原股價，持有期間有單日漲跌超過 ±11%（多為除權息／減資）的事件剔除。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from backtest_exits import COST, exit_atr, market_ok  # noqa: E402
from tech_scores import all_ids, scored  # noqa: E402

DATA = ROOT / "data"
SPLIT = "2021-01-01"
HORIZONS = [5, 20, 60]


# ---------- 訊號 ----------

def revenue_signals(sid: str, dates: pd.Series) -> dict[str, pd.Series]:
    """回傳各營收訊號在「可交易日」的布林序列（公布後第一個交易日收盤可用）"""
    f = DATA / "TaiwanStockMonthRevenue" / f"{sid}.parquet"
    empty = {k: pd.Series(False, index=dates.index) for k in ("營收創 12 月新高", "YoY 連 2 月加速", "YoY > 20%")}
    if not f.exists():
        return empty
    r = pd.read_parquet(f)
    if r.empty:
        return empty
    r = r.assign(date=pd.to_datetime(r["date"]), revenue=pd.to_numeric(r["revenue"], errors="coerce"))
    r = r.dropna(subset=["revenue"]).drop_duplicates("date", keep="last").sort_values("date").set_index("date")
    rev = r["revenue"].asfreq("MS")
    yoy = rev / rev.shift(12) - 1
    sig = pd.DataFrame({
        "營收創 12 月新高": (rev >= rev.rolling(12).max()) & rev.shift(11).notna(),
        "YoY 連 2 月加速": (yoy > yoy.shift(1)) & (yoy.shift(1) > yoy.shift(2)) & (yoy > 0),
        "YoY > 20%": yoy > 0.20,
    }).fillna(False)
    known = sig.index + pd.Timedelta(days=9)          # 下個月 10 日
    d = pd.to_datetime(dates)
    out = {}
    for k in sig:
        ev = pd.Series(False, index=dates.index)
        for t in known[sig[k].values]:
            pos = d.searchsorted(t)                   # 10 日當天（或之後第一個交易日）收盤
            if pos < len(d):
                ev.iloc[pos] = True
        out[k] = ev
    return out


def revenue_state(sid: str, dates: pd.Series) -> pd.Series:
    """每天「最近一次已公布的月營收」是否創 12 個月新高（當加分項目用）"""
    f = DATA / "TaiwanStockMonthRevenue" / f"{sid}.parquet"
    if not f.exists():
        return pd.Series(False, index=dates.index)
    r = pd.read_parquet(f)
    if r.empty:
        return pd.Series(False, index=dates.index)
    r = r.assign(date=pd.to_datetime(r["date"]), revenue=pd.to_numeric(r["revenue"], errors="coerce"))
    rev = r.dropna(subset=["revenue"]).drop_duplicates("date", keep="last").set_index("date")["revenue"].sort_index()
    rev = rev.asfreq("MS")
    hi = ((rev >= rev.rolling(12).max()) & rev.shift(11).notna()).astype(float)
    hi.index = hi.index + pd.Timedelta(days=9)
    s = hi.reindex(pd.to_datetime(dates), method="ffill").fillna(0).astype(bool)
    return pd.Series(s.values, index=dates.index)


def trust_signals(sid: str, df: pd.DataFrame) -> dict[str, pd.Series]:
    f = DATA / "TaiwanStockInstitutionalInvestorsBuySell" / f"{sid}.parquet"
    keys = ["投信連買 3 天", "投信連買 3 天＋買超 ≥ 1% 成交量", "投信連買 3 天＋買超 ≥ 3% 成交量",
            "投信連買 3 天＋買超 ≥ 1%＋站上月線", "投信連買 5 天"]
    empty = {k: pd.Series(False, index=df.index) for k in keys}
    if not f.exists():
        return empty
    t = pd.read_parquet(f)
    if t.empty:
        return empty
    t = t[t["name"] == "Investment_Trust"]
    net = (pd.to_numeric(t["buy"], errors="coerce") - pd.to_numeric(t["sell"], errors="coerce"))
    net = pd.Series(net.values, index=t["date"].astype(str)).groupby(level=0).sum()
    net = net.reindex(df["date"].astype(str)).fillna(0).values
    buy = net > 0
    streak = np.zeros(len(buy), dtype=int)
    for i in range(len(buy)):
        streak[i] = streak[i - 1] + 1 if buy[i] and i else int(buy[i])
    vol3 = pd.Series(df["volume"].values).rolling(3).sum().values
    net3 = pd.Series(net).rolling(3).sum().values
    ratio = np.where(vol3 > 0, net3 / vol3, 0)
    first3, first5 = streak == 3, streak == 5            # 只在剛滿 3／5 天那天觸發一次
    above = (df["close"] >= df["ma20"]).values
    raw = {"投信連買 3 天": first3, "投信連買 3 天＋買超 ≥ 1% 成交量": first3 & (ratio >= 0.01),
           "投信連買 3 天＋買超 ≥ 3% 成交量": first3 & (ratio >= 0.03),
           "投信連買 3 天＋買超 ≥ 1%＋站上月線": first3 & (ratio >= 0.01) & above,
           "投信連買 5 天": first5}
    return {k: pd.Series(v, index=df.index) for k, v in raw.items()}


# ---------- 1. 事件研究 ----------

def forward(stocks: dict[str, pd.DataFrame]) -> dict[int, pd.DataFrame]:
    """fwd[h]：日期 × 股票，訊號日隔天開盤買、持有 h 天收盤的報酬（期間有異常跳動則 NaN）"""
    out = {}
    for h in HORIZONS:
        cols = {}
        for sid, df in stocks.items():
            o, c = df["open"].values, df["close"].values
            jump = (pd.Series(c).pct_change().abs() > 0.11).astype(int)
            bad = jump.rolling(h + 1).sum().shift(-(h + 1)).values > 0
            r = np.full(len(df), np.nan)
            n = len(df) - h - 1
            if n > 0:
                r[:n] = c[h:h + n] / o[1:1 + n] - 1
            r[bad] = np.nan
            cols[sid] = pd.Series(r, index=df["date"].astype(str).values)
        out[h] = pd.DataFrame(cols).sort_index()
    return out


def event_table(events: dict[str, dict[str, pd.Series]], fwd: dict[int, pd.DataFrame],
                stocks: dict[str, pd.DataFrame], a: str, b: str) -> pd.DataFrame:
    base = {h: f.mean(axis=1) for h, f in fwd.items()}
    rows = []
    names = next(iter(events.values())).keys()
    for k in names:
        ex = {h: [] for h in HORIZONS}
        for sid, ev in events.items():
            d = stocks[sid]["date"].astype(str)
            hit = d[ev[k].values]
            hit = hit[(hit >= a) & (hit < b)]
            for h in HORIZONS:
                r = fwd[h][sid].reindex(hit.values) - base[h].reindex(hit.values)
                ex[h] += list(r.dropna().values)
        row = {"訊號": k, "事件數": len(ex[20])}
        for h in HORIZONS:
            x = np.array(ex[h])
            row[f"{h} 天超額"] = f"{x.mean():+.2%}" if len(x) else "—"
            if h == 20:
                row["20 天勝過大盤"] = f"{(x > 0).mean():.0%}" if len(x) else "—"
                row["20 天 t 值"] = f"{x.mean() / x.std() * np.sqrt(len(x)):.1f}" if len(x) > 1 else "—"
        rows.append(row)
    return pd.DataFrame(rows)


# ---------- 2. 當加分項目 ----------

def addon_trades(stocks, mkt, cond: dict[str, pd.Series]) -> pd.DataFrame:
    rows = []
    for sid, df in stocks.items():
        jump = ((df["close"] / df["close"].shift() - 1).abs() > 0.11).values
        sig = (df["score"].values >= 60) & df["date"].map(mkt).fillna(False).values.astype(bool)
        c = cond[sid].values
        i = 60
        while i < len(df) - 2:
            if not sig[i]:
                i += 1
                continue
            e = i + 1
            entry = df.at[e, "open"]
            x, px = exit_atr(df, e, entry, 3, 0.10)
            x = max(x, e)
            if not jump[e:x + 1].any():
                rows.append({"entry_date": df.at[e, "date"], "flag": bool(c[i]), "ret": px / entry - 1 - COST})
            i = x + 1
    return pd.DataFrame(rows)


def addon_table(t: pd.DataFrame, label: str) -> pd.DataFrame:
    rows = []
    for title, a, b in [("訓練期", "2015-01-01", SPLIT), ("驗證期", SPLIT, "2030-01-01")]:
        tt = t[(t["entry_date"] >= a) & (t["entry_date"] < b)]
        for flag, name in [(True, f"有：{label}"), (False, "沒有")]:
            g = tt[tt["flag"] == flag]["ret"]
            w, l = g[g > 0], g[g <= 0]
            rows.append({"期間": title, "BUY 分組": name, "交易數": len(g), "勝率": f"{(g > 0).mean():.0%}",
                         "平均報酬": f"{g.mean():+.2%}", "中位數": f"{g.median():+.2%}",
                         "獲利因子": f"{w.sum() / -l.sum():.2f}" if len(l) else "—"})
    return pd.DataFrame(rows)


def main():
    stocks = {sid: df for sid in all_ids() if not (df := scored(sid)).empty}
    end = max(df["date"].max() for df in stocks.values())
    print(f"# 月營收動能、投信連續買超回測（股票 {len(stocks)} 檔，股價到 {end}）\n")
    fwd = forward(stocks)
    rev = {sid: revenue_signals(sid, df["date"]) for sid, df in stocks.items()}
    tru = {sid: trust_signals(sid, df) for sid, df in stocks.items()}
    for title, a, b in [("訓練期 2015～2020", "2015-01-01", SPLIT), ("驗證期 2021～2026", SPLIT, "2030-01-01")]:
        print(f"## 事件研究｜{title}（超額＝減掉同一天股票池平均）\n")
        print(pd.concat([event_table(rev, fwd, stocks, a, b), event_table(tru, fwd, stocks, a, b)])
              .to_markdown(index=False))
        print()

    mkt = market_ok()
    print("## 當加分項目：現行近似 BUY 分成有／沒有該條件（出場 ATR×3＋上限 -10%）\n")
    rs = {sid: revenue_state(sid, df["date"]) for sid, df in stocks.items()}
    print(addon_table(addon_trades(stocks, mkt, rs), "最新月營收創 12 月新高").to_markdown(index=False))
    print()
    # 投信：訊號日前 5 個交易日內出現過「連買 3 天＋≥1%」
    ts = {sid: v["投信連買 3 天＋買超 ≥ 1% 成交量"].astype(int).rolling(5, min_periods=1).max().astype(bool)
          for sid, v in tru.items()}
    print(addon_table(addon_trades(stocks, mkt, ts), "近 5 天投信連買 3 天＋≥1%").to_markdown(index=False))


if __name__ == "__main__":
    main()
