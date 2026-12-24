"""每月換股回測：強勢股、營收創高，重點看長期勝率（研究用，不影響每天選股）

uv run --with tabulate python -m research.backtest_rotation

- 選股規則直接用 stock_strategies/rotation.py 的 choose()，跟紙上追蹤一致
- 每月 11 日起第一個交易日收盤後選股，下一個交易日收盤換股，各檔等權重，扣交易成本
- 長期勝率：期間內任一天開始、持有 1 年（245 日）或 3 年（735 日）的結果
- 敏感度：拿掉整段漲最多的 20 檔再跑一次，看有多少優勢是靠股票池本來就挑到大贏家
限制：股票池是現在的成分股與追蹤清單（倖存者偏差，報酬偏高）；不計股利、滑價；3 年視窗互相重疊，獨立樣本只有約 3 段。
"""

import pandas as pd

from research.backtest_portfolio import PRICE_DIR, read_prices
from research.backtest_risk_controls import adjust
from stock_strategies.performance_atr import COST
from stock_strategies.rotation import POOL, choose

START = "2016-05-01"
PERIODS = [("2016～2021", START, "2021-12-31"), ("2022～2026/6", "2022-01-01", "2026-06-30"), ("2026 下半年", "2026-07-01", None)]


def load():
    index = read_prices(PRICE_DIR / "TAIEX.parquet")["close"]
    close, rev = {}, {}
    for f in sorted(PRICE_DIR.glob("*.parquet")):
        if f.stem in ("TAIEX", "TWII"):
            continue
        b = read_prices(f)
        close[f.stem] = adjust(b[b.index.isin(index.index)])["close"].reindex(index.index).ffill(limit=10)
        r = PRICE_DIR.parent / "TaiwanStockMonthRevenue" / f.name
        if r.exists() and not (d := pd.read_parquet(r)).empty:
            per = pd.PeriodIndex([f"{int(y)}-{int(m):02d}" for y, m in zip(d["revenue_year"], d["revenue_month"])], freq="M")
            rev[f.stem] = pd.Series(pd.to_numeric(d["revenue"]).values, index=per).groupby(level=0).last()
    return index, pd.DataFrame(close), pd.DataFrame(rev).sort_index()


def run(ret: pd.DataFrame, plan: dict, slots: int, below: pd.Series | None = None) -> pd.Series:
    """below 有給時：大盤前一天收在季線下就減半"""
    w, tgt, nav, out, half, prev = {}, {}, 1.0, {}, False, None
    for d in ret.index:
        r = ret.loc[d]
        g = sum(v * r[s] for s, v in w.items())
        nav *= 1 + g
        w = {s: v * (1 + r[s]) / (1 + g) for s, v in w.items()}
        now = bool(below is not None and prev is not None and below[prev])
        if prev in plan or now != half:
            if prev in plan:
                tgt = {s: 1 / max(slots, len(plan[prev])) for s in plan[prev]}
            half = now
            new = {s: v * (.5 if half else 1) for s, v in tgt.items()}
            nav *= 1 - sum(abs(new.get(s, 0) - w.get(s, 0)) for s in {*new, *w}) * COST / 2
            w = new
        out[d], prev = nav, d
    return pd.Series(out)


def odds(v: pd.Series, index: pd.Series, h: int) -> str:
    f, i = (v.shift(-h) / v - 1).dropna(), index.shift(-h) / index - 1
    beat = "—" if v.corr(index) > 0.999999 else f"{(f > i[f.index]).mean():.0%}"      # 大盤自己不比
    return f"{(f > 0).mean():.0%}／{beat}／{f.min():+.0%}"


def main():
    index, close_all, rev = load()
    span = index.index[index.index >= START]
    print(f"# 每月換股回測\n\n股票池 {close_all.shape[1]} 檔，行情 {span[0]:%Y-%m-%d}～{span[-1]:%Y-%m-%d}\n")
    grown = (close_all.loc[span].ffill().iloc[-1] / close_all.loc[span].bfill().iloc[0]).nlargest(20).index
    days = pd.Series(index.index, index=index.index)
    decide = [g.iloc[0] for _, g in days[days.dt.day >= 11].groupby(days.dt.to_period("M"))]
    below = index < index.rolling(60).mean()
    for title, close in [("全部股票池", close_all), ("拿掉整段漲最多的 20 檔", close_all.drop(columns=grown))]:
        ret, curves = close.pct_change(fill_method=None).fillna(0).loc[span], {"大盤": index[span] / index[span[0]]}
        for top in (10, 20):
            plans = {d: choose(close.loc[:d], rev, top) for d in decide if len(close.loc[:d]) >= 250}
            for rule in next(iter(plans.values())):
                if rule == POOL and top == 10:
                    continue
                name = rule if rule == POOL else f"{rule} {top} 檔"
                plan = {d: p[rule] for d, p in plans.items()}
                curves[name] = run(ret, plan, 0 if rule == POOL else top)
                if top == 20:
                    curves[name + "＋跌破季線減半"] = run(ret, plan, 0 if rule == POOL else top, below)
        rows = []
        for name, v in curves.items():
            row = {"做法": name, "年化": f"{v.iloc[-1] ** (245 / len(v)) - 1:+.0%}", "最大回撤": f"{(v / v.cummax() - 1).min():.0%}",
                   "1 年 賺錢／贏大盤／最差": odds(v, index, 245), "3 年 賺錢／贏大盤／最差": odds(v, index, 735)}
            for label, a, b in PERIODS:
                x = v[a:b]
                row[label + " 累積"] = f"{x.iloc[-1] / x.iloc[0] - 1:+.0%}"
            rows.append(row)
        print(f"## {title}\n\n{pd.DataFrame(rows).to_markdown(index=False)}\n")


if __name__ == "__main__":
    main()
