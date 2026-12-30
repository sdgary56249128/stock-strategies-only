"""三大法人金額、外資前 50 名（數字都是編的）"""

from datetime import date

import pytest

import flow_report
from stock_strategies import flows

D = date(2026, 12, 30)
A = [["自營商(自行買賣)", "", "", "300,000,000"], ["自營商(避險)", "", "", "-100,000,000"], ["投信", "", "", "500,000,000"],
     ["外資及陸資(不含外資自營商)", "", "", "-2,000,000,000"], ["外資自營商", "", "", "0"], ["合計", "40,000,000,000", "41,300,000,000", "-1,300,000,000"]]
B = [["外資及陸資合計", "", "", "100,000,000"], ["　外資及陸資(不含自營商)", "", "", "100,000,000"], ["　外資自營商", "", "", "0"], ["投信", "", "", "0"],
     ["自營商合計", "", "", "50,000,000"], ["　自營商(自行買賣)", "", "", "50,000,000"], ["　自營商(避險)", "", "", "0"], ["三大法人合計*", "0", "0", "150,000,000"]]


def web(monkeypatch, a, b, a_day="20261230", b_day="20261230"):
    monkeypatch.setattr(flows, "get", lambda url, p: {"date": a_day, "data": a} if "twse" in url else {"date": b_day, "tables": [{"data": b}]})


def test_listed_market_first_otc_only_total(monkeypatch):
    web(monkeypatch, A, B)
    text = flows.format_amounts(D, flows.amounts(D), 100_000_000_000)
    assert "*合計 −13.0*" in text and "外資 −20.0\n" in text and "自營 +2.0（自行 +3.0、避險 −1.0）" in text
    assert "法人成交比重 40.6%" in text and text.endswith("上櫃合計 +1.5")
    assert "法人成交比重 還沒公布" in flows.format_amounts(D, flows.amounts(D), None)


def test_turnover_needs_the_right_day(monkeypatch):
    monkeypatch.setattr(flows, "get", lambda u, p: {"data": [["115/12/29", "1", "5"], ["115/12/30", "1", "1,234"]]})
    assert flows.turnover(D) == 1234 and flows.turnover(date(2026, 12, 31)) is None


@pytest.mark.parametrize("days", [("20261229", "20261230"), ("20261230", "20261229")])
def test_yesterday_is_not_sent_as_today(monkeypatch, days):
    web(monkeypatch, A, B, *days)
    assert flows.amounts(D) is None


def test_wrong_total_is_refused(monkeypatch):
    web(monkeypatch, A[:-1] + [["合計", "", "", "9,000,000,000"]], B)
    with pytest.raises(ValueError):
        flows.amounts(D)


def test_foreign_reads_listed_only_and_checks_day(monkeypatch):
    asked = []
    row = [" ", "1101  ", "甲      ", *["0"] * 8, "-2,000"]
    monkeypatch.setattr(flows, "get", lambda u, p: asked.append(u) or {"date": "20261230", "fields": ["", "證券代號", "證券名稱"] + ["股"] * 9, "data": [row, [" ", "046119", "權證", *["0"] * 8, "9,000"], [" ", "009828", "ETF", *["0"] * 8, "0"]]})
    assert flows.foreign(D) == [{"code": "1101", "name": "甲", "shares": -2000.0}, {"code": "009828", "name": "ETF", "shares": 0.0}] and len(asked) == 1 and "twse" in asked[0]
    assert flows.foreign(date(2026, 12, 31)) is None


def test_rank_by_lots():
    rows = [{"code": str(1000 + i), "name": "甲*", "shares": (i + 1) * 1000.0} for i in range(60)] + [
        {"code": "9001", "name": "賣", "shares": -5000.0}, {"code": "9002", "name": "賣多", "shares": -1234567.0}, {"code": "9003", "name": "無", "shares": 0.0}]
    buy, sell = flows.rank(rows)
    assert len(buy) == 50 and buy[0]["code"] == "1059" and [r["code"] for r in sell] == ["9002", "9001"]
    text = flows.format_top(D, buy, True, {"1059"})
    assert "1. 📌1059 甲 +60\n" in text and "甲*" not in text and len(text) < 4000
    assert "9002 賣多 −1,235\n" in flows.format_top(D, sell, False, set())


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setattr(flow_report, "STATE", tmp_path / "flow.json")
    monkeypatch.setattr(flow_report, "should_skip", lambda: False)
    monkeypatch.setattr(flow_report, "taipei_today", lambda: D)
    monkeypatch.setattr(flow_report.time, "sleep", lambda s: None)
    sent = []
    monkeypatch.setattr(flow_report, "send_telegram", sent.append)

    def go(kind, make):
        monkeypatch.setitem(flow_report.JOBS, kind, make)
        monkeypatch.setattr("sys.argv", ["flow_report.py", kind])
        return flow_report.main()
    return go, sent, monkeypatch


def test_waits_then_sends_once(run):
    go, sent, _ = run
    left = [None, None, ["好"]]
    assert go("amount", lambda d: left.pop(0)) == 0 and sent == ["好"]
    assert go("amount", lambda d: ["又一次"]) == 0 and sent == ["好"]


def test_never_published_is_a_failure(run):
    go, sent, _ = run
    assert go("top50", lambda d: None) == 1 and sent == []


def test_second_message_failure_does_not_repeat_the_first(run):
    go, sent, mp = run

    def flaky(text):
        if text == "賣":
            raise RuntimeError
        sent.append(text)
    mp.setattr(flow_report, "send_telegram", flaky)
    with pytest.raises(RuntimeError):
        go("top50", lambda d: ["買", "賣"])
    mp.setattr(flow_report, "send_telegram", sent.append)
    assert go("top50", lambda d: ["買", "賣"]) == 0 and sent == ["買", "賣"]
