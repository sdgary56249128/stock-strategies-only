#!/bin/zsh
# 全部檢查：程式測試＋介面檢查（假資料，不讀真的持股、不連外部服務）
#   zsh mac/check.zsh            全部，約 90 秒
#   zsh mac/check.zsh --fast     只跑程式測試和靜態規則，約 5 秒
# 結束碼：0 全部通過，1 有沒通過的
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
cd "${0:A:h:h}" || exit 1
result=0
uv run pytest -q || result=1
[[ "$1" == --fast ]] || node tests/ui/check.mjs || result=1
[[ $result == 0 ]] && echo "✓ 全部通過" || echo "✗ 有檢查沒通過"
exit $result
