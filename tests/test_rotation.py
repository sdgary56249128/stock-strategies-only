import numpy as np
import pandas as pd
import pytest

from stock_strategies import rotation as ro
from stock_strategies.performance_atr import COST


def frame(cols, end="2026-12-23"):
    return pd.DataFrame(cols, index=pd.bdate_range(end=end, periods=250))


def test_choose_ranks_and_needs_revenue_high():
    up, flat = np.linspace(100, 200, 250), np.full(250, 100.0)
    short = up.copy()
    short[:5] = np.nan
    close = frame({"1111": up, "2222": flat, "3333": short})
    months = pd.period_range("2025-12", "2026-11", freq="M")
    rev = pd.DataFrame({"1111": range(12), "2222": range(12, 0, -1), "3333": range(12)}, index=months)
    p = ro.choose(close, rev, top=1)
    assert p["近 3 月最強"] == p["近半年最強"] == p["營收創高＋近一年高點"] == ["1111"]
    assert p[ro.POOL] == ["1111", "2222"]                    # 上市不到一年的不列入
    assert ro.choose(close, rev.iloc[:-1], top=1)["營收創高＋近一年高點"] == []   # 上個月營收還沒公布


def test_split_is_not_a_crash():
    assert ro.day_return(100, 25, 26) == pytest.approx(0.04)
    assert ro.day_return(100, 95, 91) == pytest.approx(-0.09)


def test_decision_days():
    assert ro.is_decision("2026-12-23", None)
    assert not ro.is_decision("2026-12-24", "2026-12") and not ro.is_decision("2027-01-08", "2026-12")
    assert ro.is_decision("2027-01-11", "2026-12")


def test_picks_enter_next_close_and_pay_cost():
    st = ro.new_state("2026-12-23")
    st["pending"] = {n: ["1111"] for n in [*ro.RULES, ro.POOL]}
    st["buy"]["wait"] = ["2222"]
    ro.step(st, "2026-12-24", {"1111": .1, "2222": .1}, .05, [])
    v = ro.navs(st)
    assert st["start"] == "2026-12-24" and v[ro.INDEX] == 100                      # 進場當天的漲跌不算
    assert v[ro.POOL] == pytest.approx(100 * (1 - COST / 2))
    ro.step(st, "2026-12-25", {"1111": .1, "2222": -.09}, .05, [])
    v = ro.navs(st)
    assert v[ro.INDEX] == pytest.approx(105)
    assert v[ro.POOL] == pytest.approx(100 * (1 - COST / 2) * 1.1)
    assert v["近半年最強"] == pytest.approx((100 - 5 * COST / 2) + 0 + 5 * .1, abs=.01)    # 只有 1 檔時其餘留現金
    assert not st["buy"]["pos"] and v[ro.BUY] == pytest.approx(100 - .9, abs=.07)   # -8% 停損


def test_monthly_change_keeps_total():
    b = {"cash": 0.0, "pos": {"1111": 60.0, "2222": 40.0}}
    ro.rebalance(b, ["2222", "3333"], 2)
    assert b["pos"]["2222"] == b["pos"]["3333"] and b["cash"] == pytest.approx(0)
    assert sum(b["pos"].values()) == pytest.approx(100 - 120 * COST / 2)


def test_view_for_page(tmp_path, monkeypatch):
    monkeypatch.setattr(ro, "DIR", tmp_path)
    assert ro.view(set())["items"] == []
    st = ro.new_state("2026-12-23")
    st |= {"picks": {"近 3 月最強": ["1111"]}, "names": {"1111": "甲"}}
    (tmp_path / "state.json").write_text(ro.json.dumps(st))
    v = {x["name"]: x for x in ro.view({"1111"})["items"]}
    assert set(v) == set(ro.navs(st)) and all(x["ret"] is None for x in v.values())      # 每種做法都有分類
    assert v["近 3 月最強"]["type"] == "激進" and v["近 3 月最強"]["picks"] == [{"code": "1111", "name": "甲", "mine": True}]
