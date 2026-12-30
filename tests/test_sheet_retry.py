"""Google 試算表暫時停擺時隔一段時間再試（2026-12-29 收盤選股因為 503 整個失敗）；打錯參數不會照常執行"""

import re
import subprocess
import sys
from pathlib import Path

import gspread
import pytest
import requests

from stock_strategies import cli, sheet

ROOT = Path(__file__).resolve().parents[1]


def answer(code: int):
    r = requests.Response()
    r.status_code, r._content = code, b'{"error": {"code": %d, "message": "x", "status": "x"}}' % code
    return r


@pytest.fixture
def client(monkeypatch):
    def make(*codes):
        left, slept = list(codes), []
        monkeypatch.setattr(sheet.time, "sleep", slept.append)
        c = sheet.RetryClient.__new__(sheet.RetryClient)
        c.timeout = None
        c.session = type("S", (), {"request": lambda self, **k: answer(left.pop(0))})()
        return c, left, slept
    return make


def test_scheduled_job_waits_minutes_and_recovers(client, monkeypatch):
    monkeypatch.setenv("SHEET_PATIENT", "1")
    c, left, slept = client(503, 503, 200)
    assert c.request("get", "u").status_code == 200 and slept == [60, 180] and left == []


def test_web_page_fails_quickly(client, monkeypatch):
    monkeypatch.delenv("SHEET_PATIENT", raising=False)
    c, _, slept = client(503, 503)
    with pytest.raises(gspread.exceptions.APIError):
        c.request("get", "u")
    assert slept == [2]


@pytest.mark.parametrize("method, code", [("post", 503), ("get", 403), ("get", 429)])
def test_no_retry_for_append_or_refusal(client, monkeypatch, method, code):
    monkeypatch.setenv("SHEET_PATIENT", "1")
    c, _, slept = client(code)
    with pytest.raises(gspread.exceptions.APIError):
        c.request(method, "u")
    assert slept == []


def test_unknown_argument_stops(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["x.py", "--dry-run"])
    cli.only("說明", "--dry-run")
    for arg, code in (("--dryrun", 2), ("--help", 0)):
        monkeypatch.setattr(sys, "argv", ["x.py", arg])
        with pytest.raises(SystemExit) as e:
            cli.only("說明", "--dry-run")
        assert e.value.code == code and "說明" in capsys.readouterr().out


def test_every_scheduled_script_checks_arguments():
    """mac/run.zsh 會執行的程式都要檢查參數，而且要在 main() 之前"""
    run = (ROOT / "mac" / "run.zsh").read_text(encoding="utf-8")
    names = set(re.findall(r"\b(\w+\.py)\b", run))
    assert len(names) >= 11
    for n in names:
        t = (ROOT / n).read_text(encoding="utf-8")
        assert re.search(r'__name__ == "__main__":\n.*\n    only\(__doc__', t), n


def test_price_alert_help_does_not_run():
    r = subprocess.run([sys.executable, "price_alert.py", "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "--dry-run" in r.stdout and "檢查 " not in r.stdout.splitlines()[-1]
