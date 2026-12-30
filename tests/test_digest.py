"""傍晚的今日整理（數字都是編的）"""

from datetime import date

import chips_report
import index_trend_report
from stock_strategies import digest

D = date(2026, 12, 30)
S = lambda d, i, act, score=60: {"date": d, "stock_id": i, "name": f"股{i}", "action": act, "signal_score": score}
P = lambda c, pct, kind="台股個股": {"code": c, "name": f"股{c}", "kind": kind, "price": 1.0, "day_pct": pct}
I = lambda f, t, day="2026-12-30": {"inst": {"date": day, "foreign": {"day": f}, "trust": {"day": t}}, "notes": [], "failed": []}
N = lambda key, text="很長的說明": {"key": key, "text": text, "warn": True}
DATA = {"positions": [P("1101", .02), P("1101", .02), P("2202", -.031), P("0099", .01, "台股ETF")], "missing": [],
        "rules": [{"name": "甲", "hit": False, "gap": .013, "text": "看一下"}, {"name": "乙", "hit": True, "gap": .01, "text": "x"}, {"name": "丙", "hit": False, "gap": -.2, "text": "x"}]}
CLOSES = {digest.INDEX: [("d", 100.0)] * 59 + [("d", 110.0)]}


def test_buy_list_compares_with_the_previous_run():
    s = [S("2026-12-30", 1, "BUY", 60), S("2026-12-30", 2, "BUY", 80), S("2026-12-30", 3, "WATCH"), S("2026-12-29", 1, "BUY"), S("2026-12-29", 4, "BUY")]
    assert digest.buys(s, D) == {"buy": 2, "watch": 1, "new": ["股2"], "gone": ["股4"]}
    assert digest.buys(s, date(2026, 12, 31)) is None and digest.buys([], D) is None


def test_a_warning_is_told_once_until_it_goes_away():
    x = {"1101": {"notes": [N("margin"), {"key": "high", "text": "好事", "warn": False}]}}
    new, now = digest.warnings(x, [])
    assert new == {"1101": ["很長的說明"]} and now == ["1101|margin"]
    x["1101"]["notes"][0]["text"] = "數字變了但還是同一件事"
    assert digest.warnings(x, now)[0] == {}
    assert digest.warnings({"1101": {"notes": []}}, now)[1] == [] and digest.warnings(x, [])[0]


def test_digest_is_one_short_message():
    text = digest.build(D, DATA, CLOSES, {"1101": I(-1446, 6433), "2202": I(5, -5, "2026-12-29")}, "🌐 期貨", {"buy": 1, "watch": 2, "new": [], "gone": []}, {"1101": ["注意"]})
    assert text.count("股1101 +2.0%　−1,446／+6,433") == 1 and "股2202 −3.1%　+5／−5（12/29）" in text and "股0099" not in text
    assert text.index("股2202") < text.index("股1101") and "甲 再漲 1.3%：看一下" in text and "乙" not in text and "丙" not in text
    assert "BUY 名單沒有變" in text and "高於月線" in text and len(text) < 1000


def test_missing_data_is_said():
    text = digest.build(D, DATA | {"missing": ["1101"]}, CLOSES, {}, None, None, {})
    assert "抓不到價格：1101" in text and "法人抓不到" in text and "外資台指期抓不到" in text and "今天沒有結果" in text


def test_failed_stock_keeps_its_old_warning(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(chips_report, "STATE", tmp_path / "s.json")
    chips_report.ledger.write(chips_report.STATE, {"warn": ["1101|margin", "2202|margin"]})
    for name, v in {"should_skip": lambda: False, "taipei_today": lambda: D, "wait_for_today_chips": lambda: True, "gather": lambda: ({}, CLOSES, DATA),
                    "futures_oi": lambda: None, "read_latest_signals": lambda limit: [], "send_telegram": sent.append}.items():
        monkeypatch.setattr(chips_report, name, v)
    monkeypatch.setattr(chips_report.deep, "collect", lambda p: {"items": {"1101": I(1, 1) | {"failed": ["融資融券"]}, "2202": I(1, 1)}})
    assert chips_report.main() == 0 and len(sent) == 1
    assert chips_report.load(chips_report.STATE)["warn"] == ["1101|margin"]


def test_paper_futures_only_when_position_changes(monkeypatch):
    sent, saved = [], []
    pd = index_trend_report.pd
    c = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-12-29", "2026-12-30"]))
    pos = {"now": 0}
    for name, v in {"should_skip": lambda: False, "taipei_today": lambda: D, "taiex": lambda: c, "snapshot": lambda c: {"甲": {"pos": pos["now"], "prev": 0}},
                    "format_message": lambda *a: "變了", "send_telegram": sent.append, "write_sheet": lambda *a: saved.append(1)}.items():
        monkeypatch.setattr(index_trend_report, name, v)
    index_trend_report.main()
    pos["now"] = 1
    index_trend_report.main()
    assert sent == ["變了"] and len(saved) == 2
