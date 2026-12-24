"""持股網頁的靜態規則（docs/design/holdings-page.md）：級距、顏色變數、圖層、動畫、吞掉的錯誤"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / "assets" / "dashboard.html").read_text(encoding="utf-8")
CSS = re.sub(r"/\*.*?\*/", "", HTML[HTML.index("<style>") + 7:HTML.index("</style>")], flags=re.S)
JS = HTML[HTML.index("<script>"):]
RULES = re.sub(r":root[^{]*\{[^}]*\}", "", CSS)
SPACE = {"0", "auto", "2px", "4px", "8px", "12px", "16px", "20px", "24px"}


def values(prop: str) -> set[str]:
    return {v.strip() for v in re.findall(rf"(?<![\w-]){prop}:([^;}}]+)", RULES)}


def test_type_scale():
    sizes = set(re.findall(r"font(?:-size)?:(?:\d+ )?([\d.]+(?:px|em|rem))", RULES))
    assert sizes <= {f"{n}px" for n in (11, 12, 13, 15, 16, 22, 28, 56)}
    assert values("font-weight") <= {"400", "500", "600"}
    assert values("line-height") <= {"var(--lh-text)", "var(--lh-tight)", "1"}


def test_spacing_scale():
    for prop in ("gap", "column-gap", "padding(?:-[a-z]+)?", "margin(?:-[a-z]+)?"):
        for v in values(prop):
            v = re.sub(r"(?:calc|max|min)\(.*\)|var\([^)]*\)", "0", v)
            assert {x.removeprefix("-") for x in v.split()} <= SPACE | {"1px"}, f"{prop}: {v}"


def test_radius_layers_and_breakpoints():
    for v in values("border-radius"):
        assert {x for x in v.split()} <= {"0"} or re.fullmatch(r"(?:(?:0|var\(--r-[a-z]+\)) ?)+", v), v
    assert all(v.startswith("var(--z-") for v in values("z-index"))
    assert set(re.findall(r"\((?:min|max)-width:(\d+)px\)", CSS)) <= {"699", "999", "1000", "1399", "1400", "2100", "2500", "3000", "3700"}


def test_colours_only_from_variables():
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", RULES)
    script = re.sub(r"&#|\"#\"|#[a-z]+", "", JS)
    assert not re.findall(r"#[0-9a-fA-F]{6}\b", script)
    defined, used = set(re.findall(r"(--[a-z0-9-]+):", CSS)), set(re.findall(r"var\((--[a-z0-9-]+)\)", HTML))
    assert used <= defined, used - defined


def test_dark_and_light_define_the_same_colours():
    blocks = [set(re.findall(r"(--[a-z0-9-]+):", b)) for b in re.findall(r"\{(color-scheme:(?:light|dark);[^}]*)\}", CSS)]
    assert len(blocks) == 3 and blocks[0] == blocks[1] == blocks[2]


def test_motion():
    """只動位移、縮放、透明度和顏色；唯一例外是展開收合的高度（details-content）"""
    fold = re.findall(r"details::details-content\{[^}]*?transition:([^;}]+)", RULES)
    for v in values("transition") - {x.strip() for x in fold}:
        assert v == "none!important" or not re.search(r"(?<![\w(-])\.?\d", re.sub(r"var\([^)]*\)", "", v)), v
        assert not re.search(r"\b(all|width|height|top|left|margin|padding|font-size)\b", v), v
    for body in re.findall(r"@keyframes \w+\{((?:[^{}]*\{[^}]*\})+)\}", CSS):
        assert set(re.findall(r"([a-z-]+):", body)) <= {"opacity", "transform"}
    assert "prefers-reduced-motion:reduce" in CSS


def test_static_styles_live_in_the_stylesheet():
    fixed = [s for s in re.findall(r'style="([^"]*)"', JS) if "${" not in s]
    assert not fixed, fixed


def test_no_swallowed_errors():
    """except 要記錄、重新丟出，或寫明為什麼可以忽略"""
    files = [ROOT / "dashboard.py", ROOT / "rotation_report.py",
             *(ROOT / "stock_strategies" / f"{n}.py" for n in ("dashboard", "watch_view", "announcements", "us_live", "etf_info", "rotation", "market_calendar"))]
    bad = []
    for f in files:
        src = f.read_text(encoding="utf-8")
        for h in (n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ExceptHandler)):
            text = "\n".join(src.splitlines()[h.lineno - 1:h.end_lineno])
            parsing = h.type is not None and "ValueError" in ast.unparse(h.type)
            if not parsing and not re.search(r"note\(|print\(|raise|error = e|#", text):
                bad.append(f"{f.name}:{h.lineno}")
    assert not bad, bad
    assert not re.findall(r"catch(?:\(\w+\))?\{\s*\}(?! ?/\*)", JS), "空的 catch 要寫原因"


def test_script_motion_uses_the_shared_variables():
    assert JS.count(".animate(") == 1 and 'cssv("--dur-"' in JS and "still.matches" in JS      # 只有 move() 能播動畫
    assert "cubic-bezier" not in JS
