import pandas as pd

from stock_strategies.holders import changes, format_message, parse

CSV = "﻿資料日期,證券代號,持股分級,人數,股數,占集保庫存數比例%\n" + "\n".join(
    f"20261204,2330  ,{t},{p},{s},{pct}" for t, p, s, pct in
    [(1, 1000, 500, 5.0), (12, 10, 100, 3.0), (15, 5, 900, 80.0), (16, 0, 0, 0.0), (17, 1015, 1500, 100.0)])


def test_parse():
    df = parse(CSV)
    r = df.iloc[0]
    assert r["date"] == "2026-12-04" and r["stock_id"] == "2330" and r["holders"] == 1015
    assert r["big1000_pct"] == 80.0 and r["big400_pct"] == 83.0 and r["small_pct"] == 5.0


def test_changes_and_message():
    a = parse(CSV)
    b = a.assign(date="2026-12-11", big1000_pct=80.5, holders=1000)
    ch = changes(pd.concat([a, b]), ["2330"])
    assert ch.iloc[0]["d_big1000"] == 0.5 and ch.iloc[0]["d_holders"] == -15
    msg = format_message(ch, {"2330": "台積電"}, {"2330": "半導體"})
    assert "籌碼集中" in msg and "2330 台積電" in msg
    assert "第一週存檔" in format_message(changes(a, ["2330"]), {}, {})
