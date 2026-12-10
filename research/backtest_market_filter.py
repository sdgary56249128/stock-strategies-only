"""大盤濾鏡改良回測：減少「站回月線又跌破」的來回洗（研究用，不影響每天選股）

uv run --with tabulate python research/backtest_market_filter.py

進場訊號沿用 backtest_exits.py 的近似：原作者技術分 ≥ 60，訊號日收盤產生、隔天開盤進場，
同一檔持有中不重複進場。只換「大盤濾鏡」，出場固定用 A 現行（+10%/-8%/20 天）與 B ATR×3 兩種各跑一次。
防過度最佳化：2015～2020 當訓練期，2021～2026 當驗證期，兩段都好才算數。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from backtest_exits import COST, exit_atr, exit_fixed, load_price  # noqa: E402
from tech_scores import all_ids, scored  # noqa: E402

SPLIT = "2021-01-01"


def hysteresis(c: pd.Series, ma: pd.Series, band: float) -> pd.Series:
    """站上均線 +band 才放行，跌破均線 −band 才關閉"""
    out, ok = [], False
    for x, m in zip(c, ma):
        if not np.isnan(m):
            if not ok and x >= m * (1 + band):
                ok = True
            elif ok and x < m * (1 - band):
                ok = False
        out.append(ok)
    return pd.Series(out, index=c.index)


def confirm(c: pd.Series, ma: pd.Series, days: int) -> pd.Series:
    """連續 days 天站上才放行、連續 days 天跌破才關閉"""
    above = (c >= ma)
    up = above.rolling(days).sum() == days
    dn = (~above).rolling(days).sum() == days
    out, ok = [], False
    for u, d in zip(up, dn):
        if not ok and u:
            ok = True
        elif ok and d:
            ok = False
        out.append(ok)
    return pd.Series(out, index=c.index)


def filters() -> dict[str, pd.Series]:
    ix = load_price("TAIEX")
    c = pd.Series(ix["close"].values, index=ix["date"])
    m20, m60 = c.rolling(20).mean(), c.rolling(60).mean()
    return {
        "無濾鏡": pd.Series(True, index=c.index),
        "現行：站上月線": c >= m20,
        "月線緩衝 ±1%": hysteresis(c, m20, 0.01),
        "月線緩衝 ±2%": hysteresis(c, m20, 0.02),
        "月線連 2 天確認": confirm(c, m20, 2),
        "月線連 3 天確認": confirm(c, m20, 3),
        "站上月線＋月線上彎": (c >= m20) & (m20 > m20.shift(5)),
        "站上季線": c >= m60,
        "月線＋季線都站上": (c >= m20) & (c >= m60),
    }


EXITS = {
    "A 現行 +10%/-8%": lambda df, i, e: exit_fixed(df, i, e),
    "B ATR×3": lambda df, i, e: exit_atr(df, i, e, 3),
}


def run(stocks: dict[str, pd.DataFrame], ok: pd.Series, exit_fn) -> pd.DataFrame:
    rows = []
    for sid, df in stocks.items():
        jump = ((df["close"] / df["close"].shift() - 1).abs() > 0.11).values
        sig = (df["score"].values >= 60) & df["date"].map(ok).fillna(False).values.astype(bool)
        i = 60
        while i < len(df) - 2:
            if not sig[i]:
                i += 1
                continue
            e = i + 1
            entry = df.at[e, "open"]
            x, px = exit_fn(df, e, entry)
            x = max(x, e)
            if not jump[e:x + 1].any():
                rows.append({"stock_id": sid, "entry_date": df.at[e, "date"], "exit_date": df.at[x, "date"],
                             "days": x - e + 1, "ret": px / entry - 1 - COST})
            i = x + 1
    return pd.DataFrame(rows)


def summarize(t: pd.DataFrame, years: float) -> dict:
    if t.empty:
        return {"交易數": 0}
    r = t["ret"]
    w, l = r[r > 0], r[r <= 0]
    return {"交易數": len(t), "每年筆數": f"{len(t) / years:.0f}", "勝率": f"{(r > 0).mean():.0%}",
            "平均報酬": f"{r.mean():+.2%}", "獲利因子": f"{w.sum() / -l.sum():.2f}" if len(l) else "—",
            "每年累計（每筆等額）": f"{r.sum() / years:+.0%}", "最差單筆": f"{r.min():+.0%}"}


def flips(ok: pd.Series, a: str, b: str) -> str:
    s = ok[(ok.index >= a) & (ok.index < b)]
    yrs = len(s) / 245
    return f"{(s.astype(int).diff().abs() == 1).sum() / 2 / yrs:.1f}"


def main():
    stocks = {sid: df for sid in all_ids() if not (df := scored(sid)).empty}
    F = filters()
    end = max(df["date"].max() for df in stocks.values())
    periods = [("訓練期 2015～2020", "2015-01-01", SPLIT), ("驗證期 2021～2026", SPLIT, "2030-01-01")]
    print(f"# 大盤濾鏡改良回測（股票 {len(stocks)} 檔，資料到 {end}）\n")
    print("近似訊號：原作者技術分 ≥ 60；隔天開盤進場；同一檔持有中不重複進場。\n")
    recent = {}
    for xname, xfn in EXITS.items():
        T = {k: run(stocks, ok, xfn) for k, ok in F.items()}
        for title, a, b in periods:
            yrs = ((pd.Timestamp(min(b, end)) - pd.Timestamp(a)).days) / 365.25
            rows = []
            for k, t in T.items():
                tt = t[(t["entry_date"] >= a) & (t["entry_date"] < b)]
                rows.append({"濾鏡": k, "每年開關次數": flips(F[k], a, b), **summarize(tt, yrs)})
            print(f"## 出場 {xname}｜{title}\n")
            print(pd.DataFrame(rows).to_markdown(index=False))
            print()
        if xname.startswith("A"):
            for k, t in T.items():
                tt = t[t["entry_date"] >= "2026-11-01"]
                recent[k] = {"濾鏡": k, "放行天數（11/01 起）": int(F[k][F[k].index >= "2026-11-01"].sum()),
                             "進場筆數": len(tt),
                             "平均報酬（未出場以 12/09 收盤計）": f"{tt['ret'].mean():+.2%}" if len(tt) else "—"}
    print("## 這次（2026/11 起）各濾鏡的表現，出場用 A 現行\n")
    print(pd.DataFrame(recent.values()).to_markdown(index=False))
    print()
    print("## 最近 15 個交易日各濾鏡狀態（✅ 放行 BUY）\n")
    tail = pd.DataFrame({k: v.iloc[-15:].map({True: "✅", False: "—"}) for k, v in F.items()})
    tail.index = [d[5:] for d in tail.index.astype(str)]
    print(tail.T.to_markdown())


if __name__ == "__main__":
    main()
