"""自營商買超、三大法人同買回測（研究用，不影響每天選股）

uv run --with tabulate python research/backtest_dealer.py

方法同 backtest_revenue_trust.py（事件研究＋當 BUY 加分項目），只換訊號。
自營商分兩種：Dealer_self（自行買賣，自己看好才買）、Dealer_Hedging（避險，多為權證避險，雜訊大）。
訊號都在「剛成立那天」觸發一次；當天收盤後才知道，隔天開盤進場。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from backtest_exits import market_ok  # noqa: E402
from backtest_revenue_trust import SPLIT, addon_table, addon_trades, event_table, forward  # noqa: E402
from tech_scores import all_ids, scored  # noqa: E402

DATA = ROOT / "data"
KEYS = ["自營商（自行）連買 3 天", "自營商（自行）連買 3 天＋≥1% 成交量", "自營商（自行）單日買超 ≥3% 成交量",
        "自營商（自行＋避險）連買 3 天", "三大法人同日買超", "三大法人連 3 天同買"]


def _streak_first(buy: np.ndarray, n: int) -> np.ndarray:
    streak = np.zeros(len(buy), dtype=int)
    for i in range(len(buy)):
        streak[i] = streak[i - 1] + 1 if buy[i] and i else int(buy[i])
    return streak == n


def dealer_signals(sid: str, df: pd.DataFrame) -> dict[str, pd.Series]:
    f = DATA / "TaiwanStockInstitutionalInvestorsBuySell" / f"{sid}.parquet"
    empty = {k: pd.Series(False, index=df.index) for k in KEYS}
    if not f.exists():
        return empty
    t = pd.read_parquet(f)
    if t.empty:
        return empty
    t = t.assign(net=pd.to_numeric(t["buy"], errors="coerce") - pd.to_numeric(t["sell"], errors="coerce"))
    w = t.pivot_table(index=t["date"].astype(str), columns="name", values="net", aggfunc="sum")
    w = w.reindex(df["date"].astype(str)).fillna(0)
    col = lambda *names: sum((w[n] for n in names if n in w), pd.Series(0.0, index=w.index)).values
    self_ = col("Dealer_self")
    dealer = col("Dealer_self", "Dealer_Hedging", "Dealer")
    foreign = col("Foreign_Investor", "Foreign_Dealer_Self")
    trust = col("Investment_Trust")
    vol = df["volume"].values.astype(float)
    vol3 = pd.Series(vol).rolling(3).sum().values
    net3 = pd.Series(self_).rolling(3).sum().values
    first3 = _streak_first(self_ > 0, 3)
    all3 = (foreign > 0) & (trust > 0) & (dealer > 0)
    raw = {
        KEYS[0]: first3,
        KEYS[1]: first3 & (np.where(vol3 > 0, net3 / vol3, 0) >= 0.01),
        KEYS[2]: (np.where(vol > 0, self_ / vol, 0) >= 0.03) & ~(np.roll(np.where(vol > 0, self_ / vol, 0) >= 0.03, 1)),
        KEYS[3]: _streak_first(dealer > 0, 3),
        KEYS[4]: all3 & ~np.roll(all3, 1),
        KEYS[5]: _streak_first(all3, 3),
    }
    return {k: pd.Series(v, index=df.index) for k, v in raw.items()}


def main():
    stocks = {sid: df for sid in all_ids() if not (df := scored(sid)).empty}
    inst_end = max(pd.read_parquet(p)["date"].max() for p in (DATA / "TaiwanStockInstitutionalInvestorsBuySell").glob("*.parquet"))
    print(f"# 自營商、三大法人同買回測（股票 {len(stocks)} 檔，法人資料到 {inst_end}）\n")
    fwd = forward(stocks)
    sig = {sid: dealer_signals(sid, df) for sid, df in stocks.items()}
    for title, a, b in [("訓練期 2015～2020", "2015-01-01", SPLIT), ("驗證期 2021～2026", SPLIT, "2030-01-01")]:
        print(f"## 事件研究｜{title}（超額＝減掉同一天股票池平均）\n")
        print(event_table(sig, fwd, stocks, a, b).to_markdown(index=False))
        print()
    mkt = market_ok()
    for k in (KEYS[1], KEYS[5]):
        print(f"## 當加分項目：BUY 前 5 天內出現「{k}」（出場 ATR×3＋上限 -10%）\n")
        cond = {sid: v[k].astype(int).rolling(5, min_periods=1).max().astype(bool) for sid, v in sig.items()}
        t = addon_trades(stocks, mkt, cond)
        print(addon_table(t, k).to_markdown(index=False))
        t["y"] = t["entry_date"].str[:4]
        yy = t.groupby(["y", "flag"])["ret"].apply(lambda r: r.clip(upper=0.3).mean()).unstack()
        print(f"\n單筆封頂 +30% 後，有該條件較好的年份：{int((yy[True] > yy[False]).sum())}/{len(yy)}\n")


if __name__ == "__main__":
    main()
