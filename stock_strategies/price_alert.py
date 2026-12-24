"""持股價位提醒（本 fork 自訂，只通知、不下單、不影響選股）

設定檔不在 repo 裡（內含個人持股）：~/.config/stock-alerts/config.json
{
  "rules": [{"symbol": "2330.TW", "name": "台積電", "op": "below" 或 "above",
             "level": 1000 或 "ma20"/"ma60", "text": "要做什麼"}],
  "margin": {"loan": 100000, "warn": 180, "collateral": {"2330.TW": 1000}},   # 股數
  "monthly": [{"day": 25, "start": "2027-01-01", "text": "..."}],
  "dates": [{"date": "2027-03-31", "text": "..."}]
}
都用收盤價判斷。同一條件只通知一次；價格離開提醒價 1% 以上才會重新啟用，避免在線上來回時一直發。
"""

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

DIR = Path.home() / ".config" / "stock-alerts"
CONFIG_FILE = DIR / "config.json"
STATE_FILE = DIR / "state.json"
REARM = 0.01
CALL, CALL_OLD = 120, 130     # 追繳線：2026-11-24 起由 130% 暫時降到 120%，何時調回沒有時間表（證交所、金管會）
SETTLE = 300             # 收盤撮合價晚幾分鐘才公布，13:30～13:35 的報價還不是收盤價


def fetch_closes(symbol: str) -> list[tuple[str, float]]:
    """Yahoo 日收盤 [(日期, 收盤價)]，舊到新"""
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                     params={"range": "6mo", "interval": "1d"}, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    r.raise_for_status()
    j = r.json()["chart"]["result"][0]
    tz = timezone(timedelta(seconds=j["meta"]["gmtoffset"]))
    closes = j["indicators"]["quote"][0]["close"]
    out = {datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d"): float(c)
           for t, c in zip(j["timestamp"], closes) if c}
    out = add_latest(out, j["meta"], tz)
    return drop_unclosed(sorted(out.items()), datetime.now(tz),
                         j["meta"]["currentTradingPeriod"]["regular"]["end"])


def add_latest(out: dict, meta: dict, tz) -> dict:
    """Yahoo 剛收盤時，日線最後一筆會有一段時間是空的；用同一份回應裡的收盤價補上"""
    price, at = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if not price or not at:
        return out
    return {datetime.fromtimestamp(at, tz).strftime("%Y-%m-%d"): float(price), **out}


def drop_unclosed(rows: list, now: datetime, session_end: float) -> list:
    """盤中執行時（例如睡眠醒來補跑）去掉今天還沒收盤的價格"""
    if rows and rows[-1][0] == now.strftime("%Y-%m-%d") and now.timestamp() < session_end + SETTLE:
        return rows[:-1]
    return rows


def level_of(rule: dict, closes: list[tuple[str, float]]) -> float | None:
    lv = rule["level"]
    if not isinstance(lv, str):
        return float(lv)
    n = int(lv.removeprefix("ma"))
    return sum(c for _, c in closes[-n:]) / n if len(closes) >= n else None


def rule_key(rule: dict) -> str:
    return f"{rule['symbol']}|{rule['op']}|{rule['level']}"


def step(op: str, price: float, level: float, fired: bool) -> tuple[bool, bool]:
    """回傳 (這次要通知, 新的已通知狀態)"""
    hit = price < level if op == "below" else price >= level
    if hit:
        return not fired, True
    clear = price >= level * (1 + REARM) if op == "below" else price < level * (1 - REARM)
    return False, fired and not clear


def check(config: dict, state: dict, closes: dict[str, list], today: date) -> tuple[list[str], dict]:
    """回傳 (通知內容, 新狀態)；抓不到股價的標的保留原狀態"""
    fired, done = dict(state.get("fired", {})), dict(state.get("done", {}))
    lines = []
    for r in config.get("rules", []):
        cs = closes.get(r["symbol"])
        lv = level_of(r, cs) if cs else None
        if lv is None:
            continue
        d, price = cs[-1]
        k = rule_key(r)
        send, fired[k] = step(r["op"], price, lv, fired.get(k, False))
        if send:
            kind = {"ma20": "月線 ", "ma60": "季線 "}.get(r["level"], "")
            word = "跌破" if r["op"] == "below" else "站上"
            lines.append(f"{'🔴' if r['op'] == 'below' else '🟢'} *{r['name']}* 收盤 {price:,.2f}，"
                         f"{word}{kind}{lv:,.2f}（{d[5:].replace('-', '/')}）\n→ {r['text']}")
    m = config.get("margin")
    if m and all(closes.get(s) for s in m["collateral"]):
        ratio = sum(closes[s][-1][1] * n for s, n in m["collateral"].items()) / m["loan"] * 100
        send, fired["margin"] = step("below", ratio, m["warn"], fired.get("margin", False))
        if send:
            lines.append(f"🔴 *整戶維持率* 估計約 {ratio:.0f}%，低於 {m['warn']}%\n→ 開券商 App 確認，追繳線 {CALL}%（暫時從 {CALL_OLD}% 調降，可能調回）")
    for x in config.get("monthly", []):
        k, ym = f"monthly|{x['day']}|{x['text']}", today.strftime("%Y-%m")
        if today.isoformat() >= x.get("start", "") and today.day >= x["day"] and done.get(k) != ym:
            lines.append(f"💰 {x['text']}")
            done[k] = ym
    for x in config.get("dates", []):
        k = f"date|{x['date']}|{x['text']}"
        if today.isoformat() >= x["date"] and k not in done:
            lines.append(f"🗓 {x['text']}")
            done[k] = today.isoformat()
    return lines, {"fired": fired, "done": done}


def symbols(config: dict) -> list[str]:
    return list(dict.fromkeys([r["symbol"] for r in config.get("rules", [])]
                              + list(config.get("margin", {}).get("collateral", {}))))


def load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_state(state: dict):
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(STATE_FILE)
