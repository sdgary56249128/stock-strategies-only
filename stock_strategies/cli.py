"""排程程式的參數檢查（本 fork 自訂）：打錯參數就停，不會照常執行、發出 Telegram"""

import sys


def only(doc: str, *allowed: str):
    """沒列在 allowed 的參數一律不執行；-h、--help 只印說明"""
    extra = [a for a in sys.argv[1:] if a not in allowed]
    if not extra:
        return
    print((doc or "").strip())
    if set(extra) <= {"-h", "--help"}:
        raise SystemExit(0)
    print(f"\n⚠️ 不認得的參數：{' '.join(extra)}，沒有執行")
    raise SystemExit(2)
