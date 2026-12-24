"""風險控管回測：同族群上限、高波動模式、跌破均線減碼（研究用，不影響每天選股）

uv run --with tabulate python -m research.backtest_risk_controls

一、選股投組：近似訊號（技術分 ≥60＋大盤站上月線）、隔天開盤進場、現行固定停利停損，最多 5 檔、每檔 20%。
    同分的股票很多，先後順序會影響結果，所以每組用 40 種隨機順序各跑一次，看中位數和「贏過現行的比例」。
二、長期持有：大盤跌破均線時減到一半或全出，隔天收盤執行（保守），每次換手扣成本。
產業用 FinMind 分類（粗，44 檔只標「電子工業」）。
限制：股票池是現在的成分股（倖存者偏差，報酬偏樂觀）、未還原股利；分割和減資用單日開盤跳空超過漲跌停來校正。
"""

import random
from collections import Counter

import numpy as np
import pandas as pd

from research.backtest_portfolio import PRICE_DIR, plan_exit, proxy_signals, read_prices, schedule_orders
from stock_strategies.datasources import get_stock_info
from stock_strategies.indicators import add_indicators
from stock_strategies.performance_atr import COST

SEEDS, SLOTS, SIZE = 40, 5, 0.20
ELEC = "半導體|電子|電腦|光電|通信|資訊|電機"
PERIODS = [("2016～2021", "2016-01-01", "2021-12-31"), ("2022～2026/6", "2022-01-01", "2026-06-30"), ("2026 下半年", "2026-07-01", "2026-12-09")]


def adjust(df: pd.DataFrame) -> pd.DataFrame:
    """漲跌幅限制 10%，開盤跳空超過 11% 視為分割／減資，之前的價格等比例調整"""
    gap = df["open"] / df["close"].shift()
    factor = gap.where((gap < 0.89) | (gap > 1.11), 1.0).fillna(1.0)
    back = factor[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    return df.mul(back, axis=0)


def simulate(days, prices, orders, exits, group, rng, *, cap=None, slots=SLOTS, size=lambda d: SIZE):
    cash, active, last, navs, n = 1.0, {}, {}, [], 0
    for day in days:
        nav = cash + sum(p[0] * (prices[s].at[day, "open"] if day in prices[s].index else last[s]) for s, p in active.items())
        count = Counter(group.get(s, "") for s in active)
        todays = list(orders.get(day, []))
        rng.shuffle(todays)
        for sig in sorted(todays, key=lambda x: -x.score):
            s, g = sig.stock_id, group.get(sig.stock_id, "")
            if s in active:
                continue
            if len(active) >= slots:
                break
            if cap and count[g] >= cap.get(g, cap.get("*", 99)):
                continue
            want = size(day) * nav
            budget = min(want, cash / (1 + COST))
            if want <= 0 or budget < want * 0.5:
                break
            entry = float(prices[s].at[day, "open"])
            if (s, day) not in exits:
                exits[s, day] = plan_exit(prices[s], day, entry, "fixed")
            active[s] = (budget / entry, *exits[s, day])
            cash -= budget * (1 + COST)
            count[g] += 1
            n += 1
        for s in [s for s, p in active.items() if p[1] == day]:
            cash += active[s][0] * active.pop(s)[2]
        for s in active:
            if day in prices[s].index:
                last[s] = float(prices[s].at[day, "close"])
        navs.append(cash + sum(p[0] * last[s] for s, p in active.items()))
    nav = np.array(navs)
    return nav[-1] - 1, (nav / np.maximum.accumulate(np.maximum(nav, 1)) - 1).min(), n


def timing(close: pd.Series, a: str, b: str) -> pd.DataFrame:
    r, rows = close.pct_change(), []
    ma = {n: close.rolling(n).mean() for n in (20, 60)}
    below = {n: (close < ma[n]) for n in ma}
    ones = pd.Series(1.0, index=close.index)
    for name, w in [("一直抱著", ones), ("跌破月線減半", ones.where(~below[20], .5)), ("跌破季線減半", ones.where(~below[60], .5)),
                    ("跌破月線減半、再破季線全出", ones.where(~below[20], .5).where(~(below[20] & below[60]), 0)),
                    ("跌破季線全出", ones.where(~below[60], 0))]:
        held = w.shift(2)                                # 收盤知道、隔天收盤換手、再隔天起算
        x = (held * r - held.diff().abs() * COST / 2)[a:b].fillna(0)
        nav = (1 + x).cumprod()
        rows.append({"做法": name, "累積報酬": f"{nav.iloc[-1] - 1:+.1%}", "最大回撤": f"{(nav / nav.cummax().clip(lower=1) - 1).min():.1%}",
                     "換手次數": int((held[a:b].diff().abs() > 0).sum())})
    return pd.DataFrame(rows)


def main():
    index = read_prices(PRICE_DIR / "TAIEX.parquet")["close"]
    sessions = index.index
    ids = sorted(p.stem for p in PRICE_DIR.glob("*.parquet") if p.stem not in ("TAIEX", "TWII"))
    prices = {}
    for s in ids:
        bars = read_prices(PRICE_DIR / f"{s}.parquet")
        prices[s] = add_indicators(adjust(bars.loc[bars.index.isin(sessions)]))
    info = get_stock_info()
    info = info[info["stock_id"].isin(ids)]
    industry = info.drop_duplicates("stock_id").set_index("stock_id")["industry_category"].to_dict()
    broad = {s: "電子" if pd.Series([industry.get(s, "")]).str.contains(ELEC).iloc[0] else "其他" for s in ids}
    print(f"# 風險控管回測\n\n股票池 {len(ids)} 檔，電子 {sum(v == '電子' for v in broad.values())} 檔；行情到 {sessions[-1]:%Y-%m-%d}\n")
    signals = proxy_signals(prices, index, pd.Timestamp("2015-12-25"), sessions[-1])
    orders, _ = schedule_orders(signals, sessions, prices)
    vol = index.pct_change().rolling(20).std().shift(1)     # 進場前一天就知道
    calm = lambda limit, high: (lambda d: SIZE * high if vol.get(d, 0) > limit else SIZE)
    variants = [("現行（不限制）", {}), ("電子最多 2 檔", dict(group=broad, cap={"電子": 2})), ("電子最多 3 檔", dict(group=broad, cap={"電子": 3})),
                ("同產業最多 2 檔", dict(group=industry, cap={"*": 2})), ("對照：總共最多 3 檔", dict(slots=3)),
                ("波動 >1.5% 不進場", dict(size=calm(.015, 0))), ("波動 >1.5% 減半", dict(size=calm(.015, .5))),
                ("波動 >2% 不進場", dict(size=calm(.02, 0))), ("波動 >2% 減半", dict(size=calm(.02, .5))),
                ("電子最多 2 檔＋波動 >1.5% 減半", dict(group=broad, cap={"電子": 2}, size=calm(.015, .5)))]
    exits = {}
    for label, a, b in PERIODS:
        days = sessions[(sessions >= a) & (sessions <= b)]
        i = index[days]
        print(f"## {label}（大盤 {i.iloc[-1] / i.iloc[0] - 1:+.1%}，最大回撤 {(i / i.cummax() - 1).min():.1%}；波動 >1.5% 的日子 {(vol[days] > .015).mean():.0%}）\n")
        base, rows = None, []
        for name, kw in variants:
            kw = {"group": {}, **kw}
            res = np.array([simulate(days, prices, orders, exits, rng=random.Random(k), **kw) for k in range(SEEDS)])
            base = res if base is None else base
            rows.append({"規則": name, "報酬中位數": f"{np.median(res[:, 0]):+.1%}", "報酬範圍（10～90%）": "～".join(f"{q:+.0%}" for q in np.quantile(res[:, 0], [.1, .9])),
                         "最大回撤中位數": f"{np.median(res[:, 1]):.1%}", "進場筆數": int(np.median(res[:, 2])),
                         "報酬贏過現行": f"{(res[:, 0] > base[:, 0]).mean():.0%}", "回撤小於現行": f"{(res[:, 1] > base[:, 1]).mean():.0%}"})
        print(pd.DataFrame(rows).to_markdown(index=False), "\n")
    print("# 長期持有時照均線減碼\n")
    basket = pd.concat({s: prices[s]["close"].reindex(sessions).ffill().pct_change() for s in ids if broad[s] == "電子"}, axis=1).mean(axis=1)
    elec = (1 + basket.fillna(0)).cumprod()
    for label, a, b in [("全期 2016～2026/12", "2016-01-01", "2026-12-09"), *PERIODS]:
        print(f"## {label}\n\n大盤：\n\n{timing(index, a, b).to_markdown(index=False)}\n\n電子股等權重（倖存者偏差，報酬偏高，只看相對差異）：\n\n{timing(elec, a, b).to_markdown(index=False)}\n")
    print("## 單日大跌 2% 以上之後\n")
    r, rows = index.pct_change(), []
    for label, a, b in [("2016～2025", "2016-01-01", "2025-12-31"), ("2026 上半年", "2026-01-01", "2026-06-30"), ("2026 下半年", "2026-07-01", "2026-12-09")]:
        hit = r[a:b][r[a:b] < -.02].index
        for h in (5, 20):
            f = (index.shift(-h) / index - 1)[hit].dropna()
            rows.append({"期間": label, "次數": len(f), "之後": f"{h} 日", "平均": f"{f.mean():+.1%}", "上漲比例": f"{(f > 0).mean():.0%}"})
    print(pd.DataFrame(rows).to_markdown(index=False))


if __name__ == "__main__":
    main()
