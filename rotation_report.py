"""每月換股紙上追蹤（本 fork 自訂；不下單、不影響選股）

週一到週五 17:00 盤後籌碼跑完後由 mac/run.zsh 接著執行；也可手動：uv run python rotation_report.py
- 每天用證交所／櫃買每日收盤更新各組淨值；漏跑的日子下次自動補
- 每月 11 日起第一個交易日重新選股並發 Telegram，其他日子不發
- 紀錄：data/rotation/（state.json、nav.csv、picks.csv）；股價表在 research/data/（不進 git）
"""

import json
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies import official_close  # noqa: E402
from stock_strategies.dashboard import index_rows, retry  # noqa: E402
from stock_strategies.datasources import get_stock_info  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.rotation import DIR as OUT, choose, day_return, format_message, is_decision, navs, new_state, step  # noqa: E402
from stock_strategies.trading_calendar import taipei_today  # noqa: E402

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "research" / "data"
CLOSES = RAW / "rotation_close.parquet"      # adj＝還原後、raw＝實際收盤


def seed() -> pd.DataFrame:
    """第一次：從研究用的股價檔建立股價表"""
    from research.backtest_portfolio import read_prices
    from research.backtest_risk_controls import adjust
    index = read_prices(RAW / "TaiwanStockPrice" / "TAIEX.parquet")["close"].tail(400)
    adj, raw = {"TAIEX": index}, {"TAIEX": index}
    for f in sorted((RAW / "TaiwanStockPrice").glob("*.parquet")):
        if f.stem in ("TAIEX", "TWII"):
            continue
        b = read_prices(f)
        b = b[b.index.isin(index.index)]
        raw[f.stem], adj[f.stem] = (x["close"].reindex(index.index).ffill(limit=10) for x in (b, adjust(b)))
    return pd.concat({"adj": pd.DataFrame(adj), "raw": pd.DataFrame(raw)}, axis=1)


def new_days(last: str, today: date) -> list[tuple[str, float]]:
    rows, m = {}, date.fromisoformat(last).replace(day=1)
    while m <= today:
        end = min(today, (m + timedelta(days=32)).replace(day=1) - timedelta(days=1))
        got = retry(lambda: index_rows(end), None)
        if got is None:
            raise RuntimeError("抓不到加權指數")
        rows |= dict(got)
        m = (m + timedelta(days=32)).replace(day=1)
    return sorted((d, c) for d, c in rows.items() if last < d <= today.isoformat())


def add_day(table: pd.DataFrame, day: str, index_close: float) -> tuple[pd.DataFrame, dict] | None:
    d = date.fromisoformat(day)
    parts = [retry(lambda f=f: f(d), {}) for f in (official_close._twse, official_close._tpex)]
    if not all(parts):
        return None
    q, prev, ret = parts[0] | parts[1], table.iloc[-1], {}
    row = prev.copy()
    for s in table["adj"].columns:
        if s == "TAIEX":
            r, close = index_close / prev["raw", s] - 1, index_close
        elif s in q and pd.notna(prev["raw", s]):
            r, close = day_return(prev["raw", s], q[s]["open"], q[s]["close"]), q[s]["close"]
        else:
            continue
        ret[s] = r
        row["adj", s], row["raw", s] = prev["adj", s] * (1 + r), close
    table = pd.concat([table, row.to_frame(pd.Timestamp(day)).T])
    return table, ret


def revenue(ids: list[str], day: str) -> pd.DataFrame:
    """補齊到上個月的營收；抓不到就讓這次失敗，明天再選，不用缺資料的結果"""
    import requests
    from research.fetch_data import H, URL, wait_quota
    need, out = pd.Period(day, "M") - 1, {}
    for i, s in enumerate(ids):
        f = RAW / "TaiwanStockMonthRevenue" / f"{s}.parquet"
        df = pd.read_parquet(f) if f.exists() else pd.DataFrame()
        per = lambda x: pd.PeriodIndex([f"{int(y)}-{int(m):02d}" for y, m in zip(x["revenue_year"], x["revenue_month"])], freq="M")
        if df.empty or per(df).max() < need:
            if i % 25 == 0:
                wait_quota()
            r = requests.get(URL, headers=H, timeout=60, params={
                "dataset": "TaiwanStockMonthRevenue", "data_id": s, "start_date": f"{(need - 14).start_time:%Y-%m-%d}"})
            r.raise_for_status()
            new = pd.DataFrame(r.json().get("data", []))
            if not new.empty:
                df = pd.concat([df, new], ignore_index=True)
                df = df.drop_duplicates(["revenue_year", "revenue_month"], keep="last")
                df.to_parquet(f)
            time.sleep(0.3)
        if not df.empty:
            out[s] = pd.Series(pd.to_numeric(df["revenue"]).values, index=per(df)).groupby(level=0).last()
    table = pd.DataFrame(out).sort_index()
    have = table.loc[need].notna().mean() if need in table.index else 0
    print(f"  {need} 營收：{have:.0%} 的股票已有資料")
    if have < 0.9:
        raise RuntimeError(f"{need} 營收還不齊，下次再選")
    return table


def official_buys() -> dict[str, list[str]]:
    from stock_strategies.sheet import get_gsheet
    out = {}
    for r in get_gsheet().worksheet("Signals").get_all_records(numericise_ignore=["all"]):
        if r["action"] == "BUY":
            xs = out.setdefault(r["date"], [])
            if r["stock_id"] not in xs:
                xs.append(r["stock_id"])
    return out


def append(path: Path, rows: list[dict]):
    pd.DataFrame(rows).to_csv(path, mode="a", header=not path.exists(), index=False)


def save(state: dict, table: pd.DataFrame):
    CLOSES.parent.mkdir(parents=True, exist_ok=True)
    table.tail(400).to_parquet(CLOSES)
    tmp = OUT / "state.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(OUT / "state.json")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / "state.json"
    table = pd.read_parquet(CLOSES) if CLOSES.exists() else seed()
    state = json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
    today, buys = taipei_today(), official_buys()
    days = new_days(f"{table.index[-1]:%Y-%m-%d}", today)
    for day, close in days:
        got = add_day(table, day, close)
        if got is None:
            print(f"⚠️ {day} 官方收盤還沒齊，下次再補")
            break
        table, ret = got
        if state:
            step(state, day, ret, ret["TAIEX"], buys.get(day, []))
            if state["start"]:
                append(OUT / "nav.csv", [{"date": day, **{k: round(v, 3) for k, v in navs(state).items()}}])
            save(state, table)
        time.sleep(3)
    last = f"{table.index[-1]:%Y-%m-%d}"
    if state is None:
        state = new_state(last)
        state["buy"]["wait"] = buys.get(last, [])
    save(state, table)
    if not state["pending"] and is_decision(last, state["month"]):
        adj = table["adj"].drop(columns="TAIEX")
        picks = choose(adj, revenue(list(adj.columns), last))
        old, state["picks"] = state.get("picks"), picks
        state["pending"], state["month"] = picks, last[:7]
        info = get_stock_info().drop_duplicates("stock_id").set_index("stock_id")["stock_name"].to_dict()
        state["names"] = {s: info[s] for s in sorted({*adj.columns, *(x for b in buys.values() for x in b)}) if s in info}
        send_telegram(format_message(state, picks, old, info, last))
        append(OUT / "picks.csv", [{"date": last, "rule": n, "rank": i, "stock_id": s, "name": info.get(s, "")}
                                   for n in picks if n != "股票池平均" for i, s in enumerate(picks[n], 1)])
        save(state, table)
        print(f"✅ {last} 選股完成，已發 Telegram")
    print(f"✅ 換股追蹤更新到 {last}" + (f"：" + "、".join(f"{k} {v:.1f}" for k, v in navs(state).items()) if state["start"] else "，下一個交易日開始計算"))


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__)
    main()
