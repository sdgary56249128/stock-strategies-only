"""個人持股網頁（本 fork 自訂）：http://127.0.0.1:8796

uv run python dashboard.py
只聽本機 127.0.0.1，並檢查 Host，外部網站無法透過瀏覽器讀到持股。
手機用 Tailscale：tailscale serve --bg --https=8443 http://127.0.0.1:8796，並把網址主機寫進 holdings.json 的 web_hosts。
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from stock_strategies import announcements, deep, ledger, rotation, us_live, watch_view  # noqa: E402
from stock_strategies.dashboard import HOLDINGS_FILE, collect  # noqa: E402
from stock_strategies.etf_info import stock_detail  # noqa: E402
from stock_strategies.oplog import note  # noqa: E402
from stock_strategies.price_alert import load  # noqa: E402
from stock_strategies.sheet import market_of, read_watchlist  # noqa: E402

PORT = 8796
PAGE = Path(__file__).resolve().parent / "assets" / "dashboard.html"
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", *(load(HOLDINGS_FILE, {}) or {}).get("web_hosts", [])}
MANIFEST = {"id": "/", "name": "Folio Studio", "short_name": "Folio", "start_url": "/", "display": "standalone", "background_color": "#121318",
            "theme_color": "#121318", "icons": [
                {"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": p} for n in (192, 512) for p in ("any", "maskable")]}
ICONS = {"/icon.svg": "image/svg+xml", "/icon-192.png": "image/png", "/icon-512.png": "image/png"}      # 檔案在 assets/
CODE = sorted({Path(m.__file__) for m in list(sys.modules.values()) if (getattr(m, "__file__", None) or "").startswith(
    str(PAGE.parent.parent / "stock_strategies"))} | {Path(__file__).resolve()})


def stamp(files) -> str:
    return datetime.fromtimestamp(max(f.stat().st_mtime for f in files)).strftime("%m/%d %H:%M:%S")


RUNNING = stamp(CODE)


def version() -> dict:
    """page＝目前網頁檔的版本；stale＝程式改了超過 10 分鐘，服務卻還沒自己重開（多半是新程式有錯）"""
    return {"page": stamp([PAGE]), "running": RUNNING, "stale": stamp(CODE) != RUNNING and idle() > 600}


def idle() -> float:
    return time.time() - max(f.stat().st_mtime for f in CODE)


def ready_to_restart() -> bool:
    """程式改過、兩分鐘沒再動、新程式載入得起來，才重開；載入失敗就繼續用舊的"""
    if stamp(CODE) == RUNNING or idle() < 120:
        return False
    r = subprocess.run([sys.executable, "-c", "import dashboard"], cwd=PAGE.parent.parent, capture_output=True, timeout=120)
    if r.returncode:
        print(f"{datetime.now():%m/%d %H:%M} 新程式載入失敗，繼續用舊的", file=sys.stderr, flush=True)
    return r.returncode == 0


def restart_when_changed():
    while True:
        time.sleep(60)
        try:
            if ready_to_restart():
                print(f"{datetime.now():%m/%d %H:%M} 程式已更新，自己重開", flush=True)
                os._exit(0)                       # launchd 的 KeepAlive 會馬上再啟動
        except Exception as e:
            note("檢查新程式失敗", e)


class Cached:
    """先回上次的內容，過期就在背景更新；完全沒有內容時才等。回應裡 refreshing＝還在更新、error＝更新失敗"""

    def __init__(self, make, ttl: float, name: str, file: Path | None = None):
        self.make, self.ttl, self.name, self.file = make, ttl, name, file
        self.lock, self.job, self.at, self.tried, self.error = threading.Lock(), None, 0.0, 0.0, None
        self.data = load(file) if file else None        # 服務重開後先用上次存的

    def _run(self):
        try:
            data = self.make()
            self.data, self.at, self.error = data, time.time(), None
            if self.file:
                tmp = self.file.with_suffix(".tmp")
                tmp.touch(mode=0o600)
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self.file)
        except Exception as e:
            self.error = e
            note(f"{self.name}更新失敗", e)
        self.tried = time.time()

    def get(self, force: bool = False) -> dict:
        with self.lock:
            empty = self.data is None
            now, busy = time.time(), self.job is not None and self.job.is_alive()
            old = now - self.at > (15 if force else self.ttl) and (force or now - self.tried > 30)
            if not busy and (old or empty):
                self.job, busy = threading.Thread(target=self._run, daemon=True), True
                self.job.start()
            job = self.job
        if empty:
            job.join()
            if self.data is None:
                raise self.error or RuntimeError(f"{self.name}沒有內容")
            busy = False
        out = {**self.data, "refreshing": busy}
        return out | {"error": f"{self.name}更新失敗，顯示上次的內容"} if self.error and not busy else out


page_data = Cached(lambda: collect(), 300, "資料", HOLDINGS_FILE.with_name("page_data.json"))
watch_data = Cached(lambda: watch_view.collect(), 600, "追蹤清單", HOLDINGS_FILE.with_name("page_watch.json"))
deep_data = Cached(lambda: deep.collect(get_data()["positions"]), 1800, "籌碼和基本面", HOLDINGS_FILE.with_name("page_deep.json"))
get_data, get_watch, get_deep = page_data.get, watch_data.get, deep_data.get


_details: dict[str, tuple[float, dict]] = {}


def get_detail(code: str) -> dict:
    hit = _details.get(code)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    d = stock_detail(code)
    if code[0].isdigit():
        d["deep"] = deep.view(code, d["spark"], d["date"])
        if d["deep"]["failed"]:
            return d                          # 有抓不到的就不記住，下次點開再試
    _details[code] = (time.time(), d)
    return _details[code][1]


_live_lock, _live = threading.Lock(), {"at": 0.0, "data": {}, "symbols": set()}


def get_live() -> dict:
    """美股盤前／盤中／盤後，30 秒內用快取"""
    positions = get_data()["positions"] + [x for x in (watch_data.data or {}).get("rows", []) if x["currency"] == "USD"]
    symbols = {p["symbol"] for p in positions}
    with _live_lock:
        if time.time() - _live["at"] > 30 or symbols != _live["symbols"]:
            _live.update(at=time.time(), data=us_live.fetch(positions), symbols=symbols)
        return _live["data"]


_codes_lock, _codes = threading.Lock(), {"at": 0.0, "watch": set()}


def my_codes() -> tuple[set[str], set[str]]:
    """(持股, 追蹤清單) 的台股個股代號；追蹤清單一小時讀一次，讀不到就沿用"""
    held = {p["symbol"].split(".")[0] for p in (load(HOLDINGS_FILE, {}) or {}).get("positions", []) if p["currency"] == "TWD"}
    with _codes_lock:
        if time.time() - _codes["at"] > 3600:
            try:
                _codes.update(at=time.time(), watch={w["stock_id"] for w in read_watchlist()})
            except Exception as e:
                _codes["at"] = time.time() - 3300          # 五分鐘後再試
                print(f"公告讀不到追蹤清單：{type(e).__name__}", file=sys.stderr, flush=True)
        return {c for c in held if market_of(c) == "台股個股"}, _codes["watch"]


def watch_news():
    while True:
        try:
            announcements.tick(datetime.now(ZoneInfo("Asia/Taipei")), lambda: set.union(*my_codes()))
        except Exception as e:
            print(f"公告檢查出錯：{type(e).__name__}: {e}", file=sys.stderr, flush=True)
        time.sleep(60)


class Handler(BaseHTTPRequestHandler):
    def reply(self, code: int, body: bytes, kind: str):
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                                    "connect-src 'self'; img-src 'self' data:; manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True          # 手機中途關掉或換頁，沒有人在等了，不用記錄

    def answer(self, fn, error: str):
        """失敗要寫進紀錄，也要讓網頁知道；紀錄只寫錯誤種類，不寫內容"""
        try:
            body, code = fn(), 200
        except Exception as e:
            print(f"{datetime.now():%m/%d %H:%M} {error}：{type(e).__name__}", file=sys.stderr, flush=True)
            body, code = {"error": error}, 503
        self.reply(code, json.dumps(body, ensure_ascii=False).encode(), "application/json")

    def do_GET(self):
        if self.headers.get("Host") not in HOSTS:
            return self.reply(403, b"forbidden", "text/plain")
        path, _, query = self.path.partition("?")
        if path == "/":
            return self.reply(200, PAGE.read_bytes().replace(b"__PAGE__", stamp([PAGE]).encode()), "text/html")
        if path == "/manifest.webmanifest":
            return self.reply(200, json.dumps(MANIFEST, ensure_ascii=False).encode(), "application/manifest+json")
        if path in ICONS:
            return self.reply(200, (PAGE.parent / path[1:]).read_bytes(), ICONS[path])
        if path == "/api/data":
            return self.answer(lambda: {**get_data("force=1" in query), "version": version()}, "抓不到資料")
        if path == "/api/live":
            return self.answer(get_live, "抓不到美股最新價")
        if path == "/api/news":
            return self.answer(lambda: announcements.view(*my_codes(), datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()), "讀不到公告")
        if path == "/api/strategy":
            return self.answer(lambda: rotation.view(my_codes()[0]), "讀不到策略追蹤")
        if path == "/api/deep":
            return self.answer(lambda: get_deep("force=1" in query), "抓不到籌碼和基本面")
        if path == "/api/watch":
            return self.answer(get_watch, "讀不到追蹤清單")
        if m := re.fullmatch(r"/api/stock/([0-9]{4,6}[A-Z]?|[A-Z][A-Z0-9.-]{0,9})", path):
            return self.answer(lambda: get_detail(m[1]), "抓不到走勢")
        self.reply(404, b"not found", "text/plain")

    def log_message(self, *args):
        pass


def warm_watch():
    """服務剛重開時先抓好追蹤清單；證交所報價逾時的話要等二十秒"""
    try:
        get_watch()
    except Exception:
        pass                        # get_watch 已寫進紀錄檔，開網頁時會再試


def keep_recording():
    """沒開網頁時也定時更新，讓每個交易日的淨資產都有紀錄"""
    while True:
        try:
            data = get_data()
            ledger.daily(datetime.now(ZoneInfo("Asia/Taipei")), load(HOLDINGS_FILE), data["fx"])
        except Exception as e:
            note("每日備份或更新沒完成", e)
        time.sleep(1800)


if __name__ == "__main__":
    threading.Thread(target=keep_recording, daemon=True).start()
    threading.Thread(target=restart_when_changed, daemon=True).start()
    threading.Thread(target=warm_watch, daemon=True).start()
    threading.Thread(target=watch_news, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
