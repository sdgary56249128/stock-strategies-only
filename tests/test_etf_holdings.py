import html
import json

import pytest

import etf_report
from stock_strategies import etf_holdings as eh


def row(code, weight, shares, units=1000, name="測試"):
    return {"code": code, "name": name, "weight": weight, "shares": shares, "units": units}


def test_parse_ezmoney():
    data = [{"AssetCode": "OUT_UNIT", "Value": 500.0, "Details": None},
            {"AssetCode": "ST", "Value": 1.0, "Details": [
                {"DetailCode": "2330 ", "DetailName": "台積電", "NavRate": 17.37, "Share": 20216000.0,
                 "TranDate": "2026-12-21T00:00:00"}]}]
    page = f'<div id="DataAsset" data-content="{html.escape(json.dumps(data))}"></div>'
    assert eh.parse_ezmoney(page) == ("2026-12-21", [row("2330", 17.37, 20216000, 500, "台積電")])


def test_parse_yuanta_resolves_arguments_and_tricky_strings():
    page = ('<div>基金權重-股票</div> 交易日期: 2026/12/21 <script>window.__NUXT__=(function(a,b,c,d){return {x:"}(",'
            'FundWeights:{StockWeights:[{code:a,ym:d,name:b,ename:"A, \\"B\\"",weights:c,qty:3000},'
            '{code:"2317",ym:d,name:"鴻海",ename:d,weights:.9,qty:5}],FutureWeights:[]}}}'
            '("2330","台積\\u002F電,)",59.79,null));</script>')
    assert eh.parse_yuanta(page) == ("2026-12-21", [row("2330", 59.79, 3000, 0, "台積/電,)"), row("2317", .9, 5, 0, "鴻海")])


def test_parse_capital_uses_holding_date():
    data = {"data": {"pcf": {"date1": "2026-12-22", "date2": "2026-12-21", "totUnit": 500.0},
                     "stocks": [{"stocNo": "2881", "stocName": "富邦金", "weight": 14.2046, "share": 6000.0}]}}
    assert eh.parse_capital(data) == ("2026-12-21", [row("2881", 14.2046, 6000, 500, "富邦金")])


def test_subscription_is_not_treated_as_buying():
    d = eh.diff([row("1", 10, 1000), row("2", 10, 1000)], [row("1", 10, 1100, 1100), row("2", 12, 1320, 1100)])
    by = {r["code"]: r for r in d["changed"]}
    assert by["1"]["pct"] == pytest.approx(0) and by["2"]["pct"] == pytest.approx(0.2)
    assert by["2"]["effect"] == pytest.approx(2)


def test_message_marks_mine_and_strips_markdown():
    d = eh.diff([row("1", 5, 1000), row("3", 1, 9000)], [row("1", 4, 800), row("2327", 2, 5000, name="國巨*")])
    text = eh.format_fund("00981A", "2026-12-21", "2026-12-22", d, {"1"})
    assert "⭐ 1 測試　-20.0%" in text and "2327 國巨　" in text and "原比重 1.00%" in text


@pytest.mark.parametrize("fund", ["0050", "00919"])
def test_index_funds_only_report_constituent_changes(fund):
    d = eh.diff([row("1", 5, 1000, 0)], [row("1", 5, 2000, 0)])
    assert eh.format_fund(fund, "2026-12-21", "2026-12-22", d, {"1"}) is None


def test_send_failure_keeps_old_snapshot_then_retry_works_once(tmp_path, monkeypatch):
    monkeypatch.setattr(eh, "DIR", tmp_path)
    monkeypatch.setattr(etf_report, "FUNDS", {"00981A": "x"})
    monkeypatch.setattr(etf_report, "load", lambda *a: {})
    monkeypatch.setattr(etf_report, "STALE_DAYS", 10**6)
    monkeypatch.setattr("sys.argv", ["etf_report.py"])
    eh.save("00981A", "2026-12-21", [row("1", 5, 1000)])
    monkeypatch.setattr(etf_report, "fetch", lambda f: ("2026-12-22", [row("2", 5, 1000)]))

    def boom(text):
        raise RuntimeError("斷線")
    monkeypatch.setattr(etf_report, "send_telegram", boom)
    with pytest.raises(RuntimeError):
        etf_report.main()
    assert eh.last_saved("00981A")[0] == "2026-12-21"
    sent = []
    monkeypatch.setattr(etf_report, "send_telegram", sent.append)
    assert etf_report.main() == 0 and etf_report.main() == 0
    assert len(sent) == 1 and eh.last_saved("00981A")[0] == "2026-12-22"
