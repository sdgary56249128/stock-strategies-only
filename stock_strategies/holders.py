"""集保大戶持股（本 fork 自訂，只顯示、不影響分數；research/strategies/big-holder.md 方案 A）

資料：集保結算所開放資料「集保戶股權分散表」（免費，每週五資料日、週末更新，只提供最新一週）
     https://opendata.tdcc.com.tw/getOD.ashx?id=1-5
做法：每週存一份到 data/tdcc/<資料日>.parquet（會跟著每日上傳進 git，當作歷史備份），
     累積半年以上再回測。

持股分級（股）：1＝1～999、2＝1,000～5,000 …、11＝200,001～400,000、12＝400,001～600,000、
     13＝600,001～800,000、14＝800,001～1,000,000、15＝1,000,001 以上、16＝差異數調整、17＝合計
"""

import io
from pathlib import Path

import pandas as pd
import requests

URL = "https://opendata.tdcc.com.tw/getOD.ashx?id=1-5"
DIR = Path(__file__).resolve().parent.parent / "data" / "tdcc"


def parse(text: str) -> pd.DataFrame:
    """原始 CSV → 每檔一列：date, stock_id, holders, big400_pct, big1000_pct, small_pct, n1..n15, p1..p15"""
    raw = pd.read_csv(io.StringIO(text.lstrip("﻿")), dtype=str)
    raw.columns = ["date", "stock_id", "tier", "people", "shares", "pct"]
    raw["stock_id"] = raw["stock_id"].str.strip()
    raw["tier"] = pd.to_numeric(raw["tier"], errors="coerce")
    for c in ("people", "shares", "pct"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce").fillna(0)
    raw = raw.dropna(subset=["tier"])
    tiers = raw[raw["tier"].between(1, 15)]
    n = tiers.pivot_table(index=["date", "stock_id"], columns="tier", values="people", aggfunc="sum").fillna(0)
    p = tiers.pivot_table(index=["date", "stock_id"], columns="tier", values="pct", aggfunc="sum").fillna(0)
    n.columns = [f"n{int(c)}" for c in n.columns]
    p.columns = [f"p{int(c)}" for c in p.columns]
    total = raw[raw["tier"] == 17].set_index(["date", "stock_id"])["people"].rename("holders")
    df = n.join(p).join(total).reset_index()
    pc = lambda ks: sum(df.get(f"p{k}", 0) for k in ks)
    df["big400_pct"] = pc(range(12, 16)).round(2)
    df["big1000_pct"] = pc([15]).round(2)
    df["small_pct"] = pc(range(1, 6)).round(2)        # 50 張以下
    df["date"] = pd.to_datetime(df["date"], format="%Y%m%d").dt.strftime("%Y-%m-%d")
    return df


def fetch_and_save() -> tuple[str, bool]:
    """抓最新一週存檔；回傳 (資料日, 是否新存)"""
    # 預設的 python-requests User-Agent 會被導到安全頁面（302 迴圈），用一般瀏覽器字串
    r = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
    r.raise_for_status()
    df = parse(r.content.decode("utf-8-sig", errors="replace"))
    if df.empty:
        raise RuntimeError("集保資料是空的")
    d = df["date"].max()
    f = DIR / f"{d.replace('-', '')}.parquet"
    if f.exists():
        return d, False
    DIR.mkdir(parents=True, exist_ok=True)
    df.to_parquet(f, index=False)
    return d, True


def history() -> pd.DataFrame:
    files = sorted(DIR.glob("*.parquet"))
    if not files:
        return pd.DataFrame()
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def changes(hist: pd.DataFrame, ids: list[str]) -> pd.DataFrame:
    """追蹤清單每檔：最新一週的大戶比例、股東人數，以及跟前一週、第一週比的變化"""
    h = hist[hist["stock_id"].isin(ids)].sort_values("date")
    rows = []
    for sid, g in h.groupby("stock_id"):
        last = g.iloc[-1]
        prev = g.iloc[-2] if len(g) > 1 else None
        first = g.iloc[0]
        rows.append({
            "stock_id": sid, "date": last["date"], "big1000": last["big1000_pct"], "big400": last["big400_pct"],
            "holders": int(last["holders"]),
            "d_big1000": None if prev is None else round(last["big1000_pct"] - prev["big1000_pct"], 2),
            "d_holders": None if prev is None else int(last["holders"] - prev["holders"]),
            "d_big1000_all": round(last["big1000_pct"] - first["big1000_pct"], 2), "weeks": len(g),
        })
    return pd.DataFrame(rows)


def format_message(ch: pd.DataFrame, names: dict[str, str], cats: dict[str, str]) -> str:
    d = ch["date"].max()
    lines = [f"👥 *集保大戶週報* {d[5:].replace('-', '/')}（只顯示，研究累積中）",
             "千張大戶＝持股 1,000 張以上的股東合計持股比例", ""]
    ok = ch.dropna(subset=["d_big1000"])
    if ok.empty:
        lines.append(f"第一週存檔：追蹤清單 {len(ch)} 檔，下週起才有週變化。")
        lines.append("")
        top = ch.sort_values("big1000", ascending=False).head(10)
        lines.append("千張大戶比例最高：")
        lines += [f"• {r.stock_id} {names.get(r.stock_id, '')} {r.big1000:.1f}%（股東 {r.holders:,} 人）"
                  for r in top.itertuples()]
        return "\n".join(lines)
    up = ok[(ok["d_big1000"] > 0) & (ok["d_holders"] < 0)].sort_values("d_big1000", ascending=False)
    dn = ok[(ok["d_big1000"] < 0) & (ok["d_holders"] > 0)].sort_values("d_big1000")
    fmt = lambda r: (f"• {r.stock_id} {names.get(r.stock_id, '')}（{cats.get(r.stock_id, '其他')}）"
                     f"大戶 {r.big1000:.1f}%（{r.d_big1000:+.2f}）｜股東 {r.d_holders:+,} 人")
    lines.append(f"🟢 *籌碼集中*（大戶比例↑、股東人數↓）{len(up)} 檔")
    lines += [fmt(r) for r in up.head(10).itertuples()] or ["（無）"]
    lines.append("")
    lines.append(f"🔴 *籌碼分散*（大戶比例↓、股東人數↑）{len(dn)} 檔")
    lines += [fmt(r) for r in dn.head(10).itertuples()] or ["（無）"]
    lines.append("")
    lines.append(f"_已累積 {int(ch['weeks'].max())} 週；約半年後回測這個訊號有沒有用_")
    return "\n".join(lines)
