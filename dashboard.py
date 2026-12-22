"""個人持股網頁（本 fork 自訂）：http://127.0.0.1:8796

uv run python dashboard.py
只聽本機 127.0.0.1，並檢查 Host，外部網站無法透過瀏覽器讀到持股。
手機用 Tailscale：tailscale serve --bg --https=8443 http://127.0.0.1:8796，並把網址主機寫進 holdings.json 的 web_hosts。
"""

import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from stock_strategies import us_live, watch_view  # noqa: E402
from stock_strategies.dashboard import HOLDINGS_FILE, collect  # noqa: E402
from stock_strategies.etf_info import stock_detail  # noqa: E402
from stock_strategies.price_alert import load  # noqa: E402

PORT = 8796
PAGE = Path(__file__).resolve().parent / "assets" / "dashboard.html"
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}", *(load(HOLDINGS_FILE, {}) or {}).get("web_hosts", [])}
TTL = 300
MANIFEST = {"name": "我的持股", "short_name": "持股", "start_url": "/", "display": "standalone", "background_color": "#0d0d0d",
            "theme_color": "#0d0d0d", "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]}
ICON = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" fill="#2a78d6"/>'
        b'<path d="M120 340l90-96 66 58 116-140" fill="none" stroke="#fff" stroke-width="38" stroke-linecap="round" stroke-linejoin="round"/></svg>')
_lock, _cache = threading.Lock(), {"at": 0.0, "data": None}


def get_data(force: bool = False) -> dict:
    """5 分鐘內用快取；更新失敗時回傳上次的資料並附上錯誤"""
    with _lock:
        age = time.time() - _cache["at"]
        if _cache["data"] and age < (15 if force else TTL):
            return _cache["data"]
        try:
            _cache.update(at=time.time(), data=collect())
        except Exception as e:
            print(f"更新失敗：{type(e).__name__}: {e}", file=sys.stderr, flush=True)
            if not _cache["data"]:
                raise
            return {**_cache["data"], "error": "更新失敗，顯示上次的資料"}
        return _cache["data"]


_details: dict[str, tuple[float, dict]] = {}


def get_detail(code: str) -> dict:
    hit = _details.get(code)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    _details[code] = (time.time(), stock_detail(code))
    return _details[code][1]


_watch_lock, _watch = threading.Lock(), {"at": 0.0, "data": None}


def get_watch() -> dict:
    with _watch_lock:
        if not _watch["data"] or time.time() - _watch["at"] > 600:
            try:
                _watch.update(at=time.time(), data=watch_view.collect())
            except Exception as e:
                print(f"追蹤清單更新失敗：{type(e).__name__}", file=sys.stderr, flush=True)
                if not _watch["data"]:
                    raise
        return _watch["data"]


_live_lock, _live = threading.Lock(), {"at": 0.0, "data": {}}


def get_live() -> dict:
    """美股盤前／盤中／盤後，30 秒內用快取"""
    positions = get_data()["positions"]
    with _live_lock:
        if time.time() - _live["at"] > 30:
            _live.update(at=time.time(), data=us_live.fetch(positions))
        return _live["data"]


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
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") not in HOSTS:
            return self.reply(403, b"forbidden", "text/plain")
        path, _, query = self.path.partition("?")
        if path == "/":
            return self.reply(200, PAGE.read_bytes(), "text/html")
        if path == "/manifest.webmanifest":
            return self.reply(200, json.dumps(MANIFEST, ensure_ascii=False).encode(), "application/manifest+json")
        if path == "/icon.svg":
            return self.reply(200, ICON, "image/svg+xml")
        if path == "/api/data":
            try:
                body, code = get_data("force=1" in query), 200
            except Exception:
                body, code = {"error": "抓不到資料，請稍後再試"}, 503
            return self.reply(code, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if path == "/api/live":
            try:
                body, code = get_live(), 200
            except Exception:
                body, code = {"error": "抓不到美股最新價"}, 503
            return self.reply(code, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if path == "/api/watch":
            try:
                body, code = get_watch(), 200
            except Exception:
                body, code = {"error": "讀不到追蹤清單，請稍後再試"}, 503
            return self.reply(code, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        if m := re.fullmatch(r"/api/stock/([0-9]{4,6}[A-Z]?)", path):
            try:
                body, code = get_detail(m[1]), 200
            except Exception:
                body, code = {"error": "抓不到走勢"}, 503
            return self.reply(code, json.dumps(body, ensure_ascii=False).encode(), "application/json")
        self.reply(404, b"not found", "text/plain")

    def log_message(self, *args):
        pass


def keep_recording():
    """沒開網頁時也定時更新，讓每個交易日的淨資產都有紀錄"""
    while True:
        try:
            get_data()
        except Exception:
            pass                    # get_data 已寫進紀錄檔
        time.sleep(1800)


if __name__ == "__main__":
    threading.Thread(target=keep_recording, daemon=True).start()
    print(f"http://127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
