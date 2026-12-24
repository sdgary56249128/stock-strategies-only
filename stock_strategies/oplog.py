"""失敗時寫進紀錄檔（stderr）：只寫時間、做什麼、錯誤種類，不寫網址、金鑰或個人內容"""

import sys
from datetime import datetime
from zoneinfo import ZoneInfo


def note(what: str, e: Exception | None):
    print(f"{datetime.now(ZoneInfo('Asia/Taipei')):%m/%d %H:%M} {what}：{type(e).__name__}", file=sys.stderr, flush=True)
