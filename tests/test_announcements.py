from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from stock_strategies import announcements as an

LIVE = [{"date": "115/12/23", "companyId": "1111", "subject": "公告本公司\r\n辦理減資", "time": "10:48", "companyAbbreviation": "甲",
         "url": {"parameters": {"serialNumber": 1, "companyId": "1111", "date": "1151223"}}},
        {"date": "115/12/23", "companyId": "9999", "subject": "別家", "time": "09:00", "companyAbbreviation": "乙", "url": {"parameters": {}}}]
at = lambda h, m=0, d=23: datetime(2026, 12, d, h, m, tzinfo=ZoneInfo("Asia/Taipei"))


@pytest.fixture
def box(monkeypatch, tmp_path):
    monkeypatch.setattr(an, "NEWS", tmp_path / "news")
    monkeypatch.setattr(an, "STATE", tmp_path / "news" / "state.json")
    monkeypatch.setattr(an.time, "sleep", lambda s: None)
    monkeypatch.setattr(an, "backfill", lambda: True)
    calls = []

    def post(path, body):
        calls.append(path)
        return {"data": LIVE} if "home_page" in path else {"data": [["", "", "", "", "", "", "公告本公司辦理減資", "", "", "內文\r\n二"]]}
    monkeypatch.setattr(an, "post", post)
    return monkeypatch, calls


def test_only_my_stocks_get_detail_and_show(box):
    _, calls = box
    an.tick(at(10), lambda: {"1111"})
    v = an.view({"1111"}, set(), "2026-12-23")
    assert len(calls) == 2 and len(v["items"]) == 1
    assert v["items"][0] | {"text": ""} == {"date": "2026-12-23", "time": "10:48", "code": "1111", "name": "甲", "subject": "公告本公司辦理減資",
                                          "text": "", "mine": True, "tag": "留意"} and v["items"][0]["text"] == "內文\n二"
    an.tick(at(10, 1), lambda: {"1111"})
    assert len(calls) == 2                                  # 還沒到下一次
    an.tick(at(10, 5), lambda: {"1111"})
    assert len(calls) == 3                                  # 內文不重抓


def test_same_item_from_open_data_is_not_duplicated(box):
    an.save(an.parse_live(LIVE[:1]))
    an.save(an.parse_open([{"發言日期": "1151223", "發言時間": "104801", "公司代號": "1111", "公司名稱": "甲", "主旨 ": "公告本公司\r\n辦理減資", "說明": "內文"}]))
    items = an.view(set(), {"1111"}, "2026-12-23")["items"]
    assert len(items) == 1 and items[0]["text"] == "內文" and not items[0]["mine"]


def test_html_codes_in_open_data_still_match(box):
    an.save(an.parse_live([{**LIVE[0], "subject": "代子公司公告"}]))
    an.save(an.parse_open([{"發言日期": "1151223", "發言時間": "104801", "公司代號": "1111", "公司名稱": "甲", "主旨 ": "代&#23376;公司公告", "說明": "A&amp;B"}]))
    items = an.view(set(), {"1111"}, "2026-12-23")["items"]
    assert len(items) == 1 and items[0]["text"] == "A&B"


def test_refused_stops_for_the_day(box):
    mp, _ = box
    n = []

    def no(*a):
        n.append(1)
        raise an.Refused("HTTP 403")
    mp.setattr(an, "post", no)
    for h in (9, 10, 11):
        an.tick(at(h), set)
    assert len(n) == 1 and an.view(set(), set(), "2026-12-23")["state"] == "refused"
    an.tick(at(9, 0, 24), set)
    assert len(n) == 2


def test_repeated_failures_slow_down(box):
    mp, _ = box
    n = []

    def slow(*a):
        n.append(1)
        raise TimeoutError
    mp.setattr(an, "post", slow)
    for m in range(0, 60):
        an.tick(at(10, m), set)
    assert len(n) == 3                                      # 10:00、10:05、10:35


def test_schedule():
    closed = {date(2026, 12, 25)}
    assert [an.interval(at(h), closed) for h in (8, 9, 14, 22)] == [None, 300, 600, None]
    assert an.interval(at(10, 0, 25), closed) is None and an.interval(at(10, 0, 26), closed) is None


def test_tags():
    assert [an.tag(s) for s in ("本公司網路資安事件說明", "召開法人說明會", "11月合併營收", "取得設備")] == ["留意", "法說", "財報", ""]
