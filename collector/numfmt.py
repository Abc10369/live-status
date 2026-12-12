"""中文数字解析：'54.2万' -> 542000，'1.2亿' -> 120000000。"""

_UNITS = {
    "万": 10_000, "w": 10_000, "W": 10_000,
    "亿": 100_000_000,
    "k": 1_000, "K": 1_000,
}


def parse_number(text, default: int = 0) -> int:
    if text is None:
        return default
    if isinstance(text, (int, float)):
        return int(text)
    s = str(text).strip().replace(",", "").replace("，", "").replace(" ", "")
    s = s.rstrip("+＋")          # 抖音会把大数字显示成 “10万+”
    if not s:
        return default
    unit = 1
    if s and s[-1] in _UNITS:
        unit = _UNITS[s[-1]]
        s = s[:-1]
    try:
        return int(round(float(s) * unit))
    except ValueError:
        return default


def human(n) -> str:
    n = int(n or 0)
    if n >= 100_000_000:
        return f"{n / 100_000_000:.2f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    return f"{n:,}"