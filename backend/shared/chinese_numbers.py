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
    last_unit = 0
    saw_zero = False
    for c in text:
        if c in digits:
            val = digits[c]
            if previous_digit and current:
                return None
            if val == 0:
                saw_zero = True
                current = 0
                previous_digit = True
            else:
                current = val
                previous_digit = True
        elif c in units:
            unit = units[c]
            if unit == 10000:
                total = (total + current) * unit
            else:
                total += (current or 1) * unit
            last_unit = unit
            current = 0
            previous_digit = False
            saw_zero = False
        else:
            return None
    if current and last_unit >= 100 and not saw_zero:
        # 口语缩写：三千二 → 3200，两万五 → 25000，三百五 → 350；三千零二 → 3002
        return total + current * (last_unit // 10)
    return total + current if text else None
