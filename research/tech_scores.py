"""每檔每天的原作者技術分（tech_score_at）快取，給回測共用（研究用）

uv run python research/tech_scores.py
- 讀 research/data/TaiwanStockPrice/，寫 research/data/tech_scores/<代號>.parquet
- 股價檔比分數檔新才重算
"""

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT))

from backtest_exits import load_price  # noqa: E402
from stock_strategies.indicators import add_indicators, tech_score_at  # noqa: E402

DATA = ROOT / "data"
OUT = DATA / "tech_scores"


def scored(sid: str) -> pd.DataFrame:
    """回傳含指標與 score 欄的日 K；有快取就用快取的分數"""
    df = load_price(sid)
    if len(df) < 120:
        return pd.DataFrame()
    df = add_indicators(df)
    f = OUT / f"{sid}.parquet"
    src = DATA / "TaiwanStockPrice" / f"{sid}.parquet"
    if f.exists() and f.stat().st_mtime >= src.stat().st_mtime:
        s = pd.read_parquet(f)
        df = df.merge(s, on="date", how="left")
    else:
        df["score"] = [tech_score_at(df.iloc[i])["score"] if i >= 60 else 0 for i in range(len(df))]
        OUT.mkdir(parents=True, exist_ok=True)
        df[["date", "score"]].to_parquet(f)
    df["score"] = df["score"].fillna(0)
    return df


def all_ids() -> list[str]:
    return sorted(p.stem for p in (DATA / "TaiwanStockPrice").glob("*.parquet") if p.stem != "TAIEX")


if __name__ == "__main__":
    ids = all_ids()
    for k, sid in enumerate(ids, 1):
        scored(sid)
        if k % 25 == 0:
            print(f"{k}/{len(ids)}", flush=True)
    print("✅ 完成")
