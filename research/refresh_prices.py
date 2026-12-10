"""把 research/data/TaiwanStockPrice/ 已有的股價檔補到最新（增量，研究用）

uv run python research/refresh_prices.py
- 只抓每檔最後日期往前 7 天之後的資料，合併去重
- 沿用 fetch_data.py 的額度控制（每小時不超過 520 次）
"""

import sys
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from fetch_data import DATA, H, URL, wait_quota  # noqa: E402


def refresh(f: Path) -> int:
    old = pd.read_parquet(f)
    if old.empty:
        return 0
    start = (pd.to_datetime(old["date"]).max() - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    wait_quota()
    j = requests.get(URL, headers=H, timeout=60,
                     params={"dataset": "TaiwanStockPrice", "data_id": f.stem, "start_date": start}).json()
    new = pd.DataFrame(j.get("data", []))
    if new.empty:
        return 0
    df = pd.concat([old, new], ignore_index=True)
    df["date"] = df["date"].astype(str)
    df = df.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)
    df.to_parquet(f)
    return len(df) - len(old)


def main():
    files = sorted((DATA / "TaiwanStockPrice").glob("*.parquet"))
    added = 0
    for i, f in enumerate(files, 1):
        try:
            added += refresh(f)
        except Exception as e:
            print(f"  {f.stem} 失敗：{e}", flush=True)
        if i % 25 == 0:
            print(f"{i}/{len(files)}", flush=True)
        time.sleep(0.3)
    print(f"✅ 完成，{len(files)} 檔共新增 {added} 列", flush=True)


if __name__ == "__main__":
    main()
