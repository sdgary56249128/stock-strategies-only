"""定期定額扣 1 倍 vs 正2 回測（研究用）

uv run --with tabulate python research/backtest_dca_leveraged.py

加權指數（Yahoo ^TWII，2000 起）模擬：每月第一個交易日收盤扣 1 單位。
- 1 倍 ETF：指數日報酬＋股利 3.5%/年 − 費用 0.4%/年
- 正2：2 ×（指數日報酬＋股利 3.5%/年）− 資金成本 1.5%/年 − 費用 1.2%/年，每日重設槓桿
假設值是近似，實際 ETF 有折溢價、轉倉與追蹤誤差。
"""

from pathlib import Path

import numpy as np
import pandas as pd

D = 252
F = Path(__file__).resolve().parent / "data" / "market" / "long_TWII.parquet"


def load() -> pd.DataFrame:
    df = pd.read_parquet(F).dropna().drop_duplicates("date").sort_values("date").reset_index(drop=True)
    r = df["close"].pct_change().fillna(0)
    df["one"] = (1 + r + (0.035 - 0.004) / D).cumprod()
    df["two"] = (1 + 2 * (r + 0.035 / D) - (0.015 + 0.012) / D).cumprod()
    df["above"] = df["close"] > df["close"].rolling(60).mean()
    df["first"] = df["date"].str[:7] != df["date"].str[:7].shift()
    return df


def dca(df: pd.DataFrame, w2) -> dict:
    """w2：每次扣款放正2 的比例（數字或 Series）；其餘放 1 倍。期末倍數與「市值／投入」最低點"""
    w = pd.Series(w2, index=df.index, dtype=float)
    buy = df["first"].astype(float)
    val = (buy * (1 - w) / df["one"]).cumsum() * df["one"] + (buy * w / df["two"]).cumsum() * df["two"]
    ratio = val / buy.cumsum()
    old = buy.cumsum() >= 12                       # 投入滿一年後才看最慘
    # 扣掉新投入的時間加權淨值，算最大回撤
    ret = ((val - buy) / val.shift() - 1).fillna(0)
    nav = (1 + ret).cumprod()
    return {"end": ratio.iloc[-1], "worst": ratio[old].min() - 1, "mdd": (nav / nav.cummax() - 1).min()}


PLANS = {"全部 1 倍": lambda d: 0.0, "1 倍 80%＋正2 20%": lambda d: 0.2, "1 倍 50%＋正2 50%": lambda d: 0.5,
         "全部正2": lambda d: 1.0, "季線上扣正2、季線下扣 1 倍": lambda d: d["above"].astype(float)}


def main():
    df = load()
    print(f"# 定期定額：1 倍 vs 正2（加權指數 {df['date'].iloc[0]}～{df['date'].iloc[-1]}，模擬）\n")
    for a, b in [("2000-01-01", "2030"), ("2000-01-01", "2010-01-01"), ("2015-01-01", "2030")]:
        x = df[(df["date"] >= a) & (df["date"] < b)].reset_index(drop=True)
        rows = []
        for k, f in PLANS.items():
            m = dca(x, f(x))
            rows.append({"方案": k, "期末／投入": f"{m['end']:.2f} 倍", "市值比投入最慘": f"{m['worst']:+.0%}",
                         "最大回撤": f"{m['mdd']:.0%}"})
        print(f"## {x['date'].iloc[0]}～{x['date'].iloc[-1]}\n\n{pd.DataFrame(rows).to_markdown(index=False)}\n")
    rows = []
    for y in (5, 10):
        n = y * D
        res = [(dca(x, 0.0)["end"], dca(x, 1.0)["end"])
               for s in range(0, len(df) - n, 21) if len(x := df.iloc[s:s + n].reset_index(drop=True))]
        r = np.array(res)
        rows.append({"持續扣": f"{y} 年", "起點數": len(r), "正2 勝過 1 倍": f"{(r[:, 1] > r[:, 0]).mean():.0%}",
                     "1 倍虧損機率": f"{(r[:, 0] < 1).mean():.0%}", "正2 虧損機率": f"{(r[:, 1] < 1).mean():.0%}",
                     "1 倍 中位／最差": f"{np.median(r[:, 0]):.2f}／{r[:, 0].min():.2f}",
                     "正2 中位／最差": f"{np.median(r[:, 1]):.2f}／{r[:, 1].min():.2f}"})
    print(f"## 每個月當起點（期末／投入）\n\n{pd.DataFrame(rows).to_markdown(index=False)}")


if __name__ == "__main__":
    main()
