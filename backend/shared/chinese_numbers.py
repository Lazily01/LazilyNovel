"""Exact integer spellings; no approximation or contextual arithmetic."""


def parse_integer(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    digits = {
        "零": 0,
        "〇": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    units = {"十": 10, "百": 100, "千": 1000, "万": 10000}
    if text and all(c in digits for c in text):
        return int("".join(str(digits[c]) for c in text))
    total, current = 0, 0
    previous_digit = False
    for c in text:
        if c in digits:
            if previous_digit and current:
                return None
            current = digits[c]
            previous_digit = True
        elif c in units:
            unit = units[c]
            if unit == 10000:
                total = (total + current) * unit
            else:
                total += (current or 1) * unit
            current = 0
            previous_digit = False
        else:
            return None
    return total + current if text else None
