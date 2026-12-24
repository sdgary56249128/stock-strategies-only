"""每月換股紙上追蹤（本 fork 自訂；只記錄和顯示，不下單、不影響選股評分）

研究：research/strategies/monthly-rotation.md
- 每月 11 日起的第一個交易日收盤後選股（上個月營收 10 日前公布完），下一個交易日收盤換股
- 對照：大盤、股票池平均、現行 BUY（正式訊號，每檔 10%、最多 10 檔、+10%／-8%／20 個交易日出場）
- 都用收盤價、扣交易成本、不計股利；全部從同一天的 100 開始
"""

import json
from pathlib import Path

import pandas as pd

from .performance_atr import COST

DIR = Path(__file__).resolve().parent.parent / "data" / "rotation"
TOP = 20
RULES = {"近 3 月最強": "mom3", "近半年最強": "mom6", "營收創高＋近一年高點": "rev_hi"}
POOL, BUY, INDEX = "股票池平均", "現行 BUY", "大盤"
# 分類與回測數字（research/results/rotation-pit-2026-12-24.md：每個月用當時的股票池、含股利；最大回撤跟每日算法比，取較差的）
# odds＝(1 年賺錢, 1 年贏大盤, 3 年贏大盤, 最大回撤)
INFO = {
    INDEX: {"type": "長期穩健", "how": "一直抱著大盤，不換股。", "odds": (82, None, None, -32)},
    POOL: {"type": "長期穩健", "how": "150 檔左右平均買，每月調回等權重。", "odds": (76, 41, 19, -30)},
    "營收創高＋近一年高點": {"type": "主動積極", "how": "上個月營收是 12 個月最高，再挑股價最接近一年高點的 20 檔，每月換股。", "odds": (76, 44, 55, -36)},
    "近 3 月最強": {"type": "激進", "how": "近 3 個月漲最多的 20 檔，每月換股。", "odds": (71, 54, 68, -51)},
    "近半年最強": {"type": "激進", "how": "近半年漲最多的 20 檔（跳過最近一個月），每月換股。", "odds": (75, 59, 53, -48)},
    BUY: {"type": "短線", "how": "每天收盤後的 BUY，漲 10%、跌 8% 或滿 20 個交易日就賣，最多 10 檔。", "odds": None,
          "note": "近似回測長期落後大盤：2016～2021 累積 +21%（大盤 +125%），2022～2026/6 累積 +11%（大盤 +153%）。"},
}
BUY_SLOTS, BUY_DAYS, TAKE, STOP = 10, 20, 0.10, -0.08


def day_return(prev: float, open_: float, close: float) -> float:
    """漲跌幅限制 10%；開盤跳空超過 11% 視為分割／減資，只算當天開盤到收盤"""
    gap = open_ / prev
    return close / open_ - 1 if gap < 0.89 or gap > 1.11 else close / prev - 1


def is_decision(day: str, last_month: str | None) -> bool:
    """每月 11 日起第一個交易日；last_month＝上次選股的月份"""
    return last_month is None or (int(day[8:]) >= 11 and day[:7] != last_month)


def choose(close: pd.DataFrame, rev: pd.DataFrame, top: int = TOP) -> dict[str, list[str]]:
    """close：還原後收盤（列＝交易日，最後一列＝選股日）；rev：月營收（列＝月份）。"""
    c = close.tail(250)
    if len(c) < 250:
        raise ValueError("股價不到 250 個交易日")
    ok = c.notna().all()
    month = pd.Period(close.index[-1], "M") - 1
    last12 = rev.reindex(pd.period_range(month - 11, month, freq="M")).reindex(columns=close.columns)
    high = last12.notna().all() & (last12.iloc[-1] >= last12.max())
    score = {"mom3": c.iloc[-1] / c.iloc[-64] - 1,
             "mom6": c.iloc[-22] / c.iloc[-127] - 1,          # 跳過最近一個月
             "rev_hi": (c.iloc[-1] / c.max()).where(high)}
    out = {name: list(score[k].where(ok).dropna().nlargest(top).index) for name, k in RULES.items()}
    return out | {POOL: list(ok[ok].index)}


def rebalance(book: dict, picks: list[str], slots: int):
    """賣掉再平均買進；檔數不足時其餘留現金"""
    nav = book["cash"] + sum(book["pos"].values())
    target = nav / max(slots, len(picks), 1)
    ids = set(book["pos"]) | set(picks)
    moved = sum(abs((target if s in picks else 0) - book["pos"].get(s, 0)) for s in ids)
    nav -= moved * COST / 2
    target = nav / max(slots, len(picks), 1)
    book["pos"] = {s: target for s in picks}
    book["cash"] = nav - target * len(picks)


def new_state(day: str) -> dict:
    return {"start": None, "last": day, "month": None, "pending": None, "index": 100.0,
            "books": {n: {"cash": 100.0, "pos": {}} for n in [*RULES, POOL]},
            "buy": {"cash": 100.0, "pos": {}, "wait": []}}


def _buy_day(book: dict, ret: dict):
    """現行 BUY：先算今天漲跌，到出場條件就以收盤賣出，再以收盤買進前一天的訊號"""
    for s, p in list(book["pos"].items()):
        p["value"] *= 1 + ret.get(s, 0)
        p["days"] += 1
        r = p["value"] / p["cost"] - 1
        if r >= TAKE or r <= STOP or p["days"] >= BUY_DAYS:
            book["cash"] += p["value"] * (1 - COST / 2)
            del book["pos"][s]
    nav = book["cash"] + sum(p["value"] for p in book["pos"].values())
    for s in book["wait"]:
        size = min(nav / BUY_SLOTS, book["cash"] / (1 + COST / 2))
        if s in book["pos"] or len(book["pos"]) >= BUY_SLOTS or size < nav / BUY_SLOTS / 2:
            continue
        book["cash"] -= size * (1 + COST / 2)
        book["pos"][s] = {"value": size, "cost": size, "days": 0}
    book["wait"] = []


def step(state: dict, day: str, ret: dict[str, float], index_ret: float, buys: list[str]):
    """推進一個交易日；ret＝每檔當天報酬，buys＝當天盤後的正式 BUY"""
    started = state["start"] is not None
    for b in state["books"].values():
        b["pos"] = {s: v * (1 + ret.get(s, 0)) for s, v in b["pos"].items()}
    if started:
        state["index"] *= 1 + index_ret
        _buy_day(state["buy"], ret)
    if state["pending"]:
        for n, b in state["books"].items():
            rebalance(b, state["pending"][n], 0 if n == POOL else TOP)
        state["pending"] = None
        if not started:
            state["start"] = day
            _buy_day(state["buy"], {})
    state["buy"]["wait"] = list(buys)
    state["last"] = day


def navs(state: dict) -> dict[str, float]:
    out = {n: b["cash"] + sum(b["pos"].values()) for n, b in state["books"].items()}
    b = state["buy"]
    return out | {BUY: b["cash"] + sum(p["value"] for p in b["pos"].values()), INDEX: state["index"]}


def format_message(state: dict, picks: dict, old: dict | None, names: dict[str, str], day: str) -> str:
    lines = [f"🔁 *每月換股追蹤* {day[5:].replace('-', '/')}（紙上，不下單）", ""]
    if state["start"]:
        lines.append(f"從 {state['start'][5:].replace('-', '/')} 到現在（扣成本、不含股利）：")
        lines += [f"• {n} {v - 100:+.1f}%" for n, v in sorted(navs(state).items(), key=lambda x: -x[1])]
    else:
        lines.append("第一次選股，下一個交易日收盤開始計算。")
    label = lambda s: f"{s} {names.get(s, '')}".strip()
    for n in RULES:
        now, before = picks[n], set((old or {}).get(n, []))
        lines += ["", f"*{n}*・{INFO[n]['type']}（{len(now)} 檔）"]
        if old:
            lines.append("新增：" + ("、".join(label(s) for s in now if s not in before) or "無"))
            lines.append("移出：" + ("、".join(label(s) for s in (old or {})[n] if s not in now) or "無"))
        else:
            lines.append("、".join(label(s) for s in now))
    lines += ["", "長期比較用，至少看一年再下結論"]
    return "\n".join(lines)


def view(held: set[str]) -> dict:
    """給持股網頁：每種做法的分類、回測勝率、追蹤成績、目前名單"""
    f = DIR / "state.json"
    if not f.exists():
        return {"start": None, "last": None, "items": []}
    state = json.loads(f.read_text(encoding="utf-8"))
    names, now = state.get("names", {}), navs(state)
    items = []
    for n, info in INFO.items():
        ids = (state.get("picks") or {}).get(n, []) if n in RULES else list(state["buy"]["pos"]) if n == BUY else []
        items.append({"name": n, **info, "ret": now[n] / 100 - 1 if state["start"] else None,
                      "picks": [{"code": s, "name": names.get(s, ""), "mine": s in held} for s in ids]})
    return {"start": state["start"], "last": state["last"], "picked": state["month"], "items": items}
