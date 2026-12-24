"""每月換股回測，用「當時的股票池」：含後來下市的股票、含股利（研究用，不影響每天選股）

.venv/bin/python -m research.backtest_rotation_pit          # 先跑 research.fetch_market_history
- 股票池：每月選股日往前三次取樣的平均成交金額最大的 150 檔上市普通股；當天就知道，不用後來的名單
- 規則跟 stock_strategies/rotation.py 相同，但只有每月取樣的價格：3 月＝三次前、半年＝六次前到一次前、一年高點＝12 次取樣的最高
- 報酬：下一個交易日收盤進場、持有到下個月換股；用除權息、減資、面額變更的參考價還原，扣交易成本
- 持有期間從市場消失的股票，分別用「照最後價格」和「全部賠光」算，真實結果在兩者之間
- 重複試驗：用 research/trials.csv 記的試驗次數算 Deflated Sharpe（Bailey & López de Prado 2014）
"""

import json
from math import e as E
from statistics import NormalDist

import numpy as np
import pandas as pd

from research.backtest_portfolio import PRICE_DIR
from stock_strategies.performance_atr import COST

DATA = PRICE_DIR.parent / "market"
TOP, POOL = 20, 150
N = NormalDist()


def day(s: str) -> pd.Timestamp:
    y, m, d = s.strip().replace("年", "/").replace("月", "/").replace("日", "").split("/")
    return pd.Timestamp(int(y) + 1911, int(m), int(d))


def load():
    files = sorted(DATA.glob("day_*.parquet"))
    dates = [pd.Timestamp(f.stem[4:]) for f in files]
    raw = {d: pd.read_parquet(f).drop_duplicates("stock_id").set_index("stock_id") for d, f in zip(dates, files)}
    keep = lambda t: t[t.index.str.fullmatch(r"[1-9]\d{3}")]
    close = pd.DataFrame({d: keep(t)["close"] for d, t in raw.items()}).T
    amount = pd.DataFrame({d: keep(t)["amount"] for d, t in raw.items()}).T
    events = []
    for kind in ("exright", "reduce", "par"):
        for f in sorted(DATA.glob(f"{kind}_*.json")):
            for x in json.loads(f.read_text(encoding="utf-8"))["data"]:
                try:
                    events.append((day(x[0]), x[1].strip(), float(x[3].replace(",", "")) / float(x[4].replace(",", ""))))
                except (ValueError, ZeroDivisionError):       # 沒有參考價的列（例如 --）不能還原，略過
                    continue
    rev = pd.DataFrame({pd.Period(f.stem[4:], "M"): pd.read_parquet(f).drop_duplicates("stock_id").set_index("stock_id")["revenue"]
                        for f in sorted(DATA.glob("rev_*.parquet"))}).T.sort_index()
    return close, amount, events, rev


def adjusted(close: pd.DataFrame, events: list) -> pd.DataFrame:
    """接成含息的價格：事件之前的價格等比例往下調"""
    out = close.copy()
    for d, s, k in events:
        if s in out.columns and 0.05 < k < 50:
            out.loc[out.index < d, s] /= k
    return out


def picks(i: int, dec: list, adj: pd.DataFrame, amount: pd.DataFrame, rev: pd.DataFrame, pool: list | None = None) -> dict[str, list]:
    d = dec[i]
    seen = amount[amount.index <= d].tail(5).mean()
    ok = adj.loc[dec[i - 12:i + 1]].notna().all()
    ids = seen[ok[ok].index].nlargest(POOL).index if pool is None else [s for s in pool if ok.get(s, False)]
    a = adj[ids]
    month = pd.Period(d, "M") - 1
    r = rev.reindex(pd.period_range(month - 11, month, freq="M")).reindex(columns=ids)
    high = r.notna().all() & (r.iloc[-1] >= r.max())
    score = {"近 3 月最強": a.loc[d] / a.loc[dec[i - 3]], "近半年最強": a.loc[dec[i - 1]] / a.loc[dec[i - 6]],
             "營收創高＋近一年高點": (a.loc[d] / a.loc[dec[i - 12]:d].max()).where(high)}
    return {"股票池平均": list(ids)} | {k: list(v.dropna().nlargest(TOP).index) for k, v in score.items()}


def run(plans: list[dict], ent: list, adj: pd.DataFrame, rule: str, lost: float) -> tuple[pd.Series, int]:
    w, out, gone = {}, {}, 0
    for i, plan in enumerate(plans[:-1]):
        ids = [s for s in plan[rule] if pd.notna(adj.at[ent[i], s])]
        slots = len(ids) if rule == "股票池平均" else TOP
        new = {s: 1 / slots for s in ids}
        cost = sum(abs(new.get(s, 0) - w.get(s, 0)) for s in {*new, *w}) * COST / 2
        r = {}
        for s in ids:
            p = adj.at[ent[i + 1], s]
            if pd.isna(p):
                later = adj[s][adj.index > ent[i + 1]].dropna()
                p = later.iloc[0] if len(later) else None       # 只是暫停交易：用恢復後的價格
            r[s] = p / adj.at[ent[i], s] - 1 if p is not None else lost
            gone += p is None
        g = sum(v * r[s] for s, v in new.items())
        out[ent[i + 1]] = (1 - cost) * (1 + g) - 1
        w = {s: v * (1 + r[s]) / (1 + g) for s, v in new.items()} if g > -1 else {}
    return pd.Series(out), gone


def deflated(r: pd.Series, trials: int, spread: float) -> float:
    """每月超額報酬的夏普，扣掉「試了很多次、挑最好的」之後，真的大於 0 的機率"""
    sr, n = r.mean() / r.std(), len(r)
    bar = spread * ((1 - np.euler_gamma) * N.inv_cdf(1 - 1 / trials) + np.euler_gamma * N.inv_cdf(1 - 1 / (trials * E)))
    return N.cdf((sr - bar) * (n - 1) ** .5 / (1 - r.skew() * sr + (r.kurt() + 2) / 4 * sr ** 2) ** .5)


def odds(r: pd.Series, bench: pd.Series, k: int) -> str:
    f = lambda x: (1 + x).rolling(k).apply(np.prod, raw=True).dropna() - 1
    a, b = f(r), f(bench)
    return f"{(a > 0).mean():.0%}／{'—' if r is bench else f'{(a > b).mean():.0%}'}／{a.min():+.0%}"


def main():
    close, amount, events, rev = load()
    adj = adjusted(close, events)
    g = pd.Series(adj.index, index=adj.index).groupby(adj.index.to_period("M"))
    pairs = [(x.iloc[0], x.iloc[1]) for _, x in g if len(x) == 2]
    dec, ent = [a for a, _ in pairs], [b for _, b in pairs]
    tr = pd.read_parquet(DATA / "taiex_tr.parquet")
    tr = pd.Series(tr["price"].astype(float).values, index=pd.to_datetime(tr["date"])).groupby(level=0).last()
    first = 12
    bench = tr.reindex(ent, method="ffill").pct_change().iloc[first + 1:]
    now = [f.stem for f in PRICE_DIR.glob("*.parquet") if f.stem.isdigit()]
    trials = pd.read_csv(PRICE_DIR.parent.parent / "trials.csv")
    count = int(trials["tried"].sum())
    print(f"# 每月換股回測：用當時的股票池\n\n{ent[first]:%Y-%m-%d}～{ent[-1]:%Y-%m-%d}，{len(bench)} 個月，含股利；大盤用加權報酬指數；"
          f"到目前為止記錄了 {count} 種試驗\n")
    for title, pool in (("當時成交金額最大的 150 檔上市股票（含後來下市的）", None), ("對照：現在的 153 檔往回測（有倖存者偏差）", now)):
        plans = [picks(i, dec, adj, amount, rev, pool) for i in range(first, len(dec))]
        res = {rule: run(plans, ent[first:], adj, rule, 0) for rule in plans[0]}
        worst = {rule: run(plans, ent[first:], adj, rule, -1)[0] for rule in plans[0]}
        excess = {k: v[0] - bench for k, v in res.items()}
        spread = float(np.std([x.mean() / x.std() for x in excess.values()], ddof=1))
        rows = []
        for name, r in {"大盤（含息）": bench, **{k: v[0] for k, v in res.items()}}.items():
            nav = (1 + r).cumprod()
            row = {"做法": name, "年化": f"{nav.iloc[-1] ** (12 / len(r)) - 1:+.1%}", "最大回撤（月）": f"{(nav / nav.cummax().clip(lower=1) - 1).min():.0%}",
                   "1 年 賺錢／贏大盤／最差": odds(r, bench, 12), "3 年 賺錢／贏大盤／最差": odds(r, bench, 36)}
            for label, a, b in (("2016～2021", "2016", "2021"), ("2022～2026", "2022", "2026")):
                row[label + " 年化"] = f"{(1 + r[a:b]).prod() ** (12 / len(r[a:b])) - 1:+.1%}"
            if name in res:
                row |= {"消失檔次": res[name][1], "消失全賠時年化": f"{(1 + worst[name]).prod() ** (12 / len(r)) - 1:+.1%}",
                        "扣掉重複試驗後可信度": f"{deflated(excess[name], count, spread):.0%}"}
            rows.append(row)
        head = list(dict.fromkeys(k for x in rows for k in x))
        print(f"## {title}\n\n| " + " | ".join(head) + " |\n|" + "---|" * len(head))
        print("\n".join("| " + " | ".join(str(x.get(k, "—")) for k in head) + " |" for x in rows) + "\n")


if __name__ == "__main__":
    main()
