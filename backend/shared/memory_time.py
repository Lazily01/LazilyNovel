"""A setting time must express time, rather than copy an actor's action."""
import re

_TIME_WORDS = (
    "凌晨", "黎明", "清晨", "早晨", "早上", "上午", "中午", "午后", "下午", "傍晚", "黄昏", "白天",
    "晚间", "晚上", "夜里", "深夜", "午夜", "天亮", "天黑", "未亮", "没亮", "没有亮", "擦黑", "日出", "日落",
    "晨光", "暮色", "当天", "当晚", "当日", "次日", "翌日", "明日", "昨日", "今日", "明天", "昨天",
    "现在", "此时", "这时", "当时", "随后", "不久", "片刻", "稍后", "回头", "同时", "期间",
    "春天", "夏天", "秋天", "冬天", "春日", "夏日", "秋日", "冬日", "春季", "夏季", "秋季", "冬季", "初春", "盛夏", "深秋", "寒冬",
    "星期", "周末", "纪元", "时代", "年间", "年月", "生日", "春节", "除夕", "元旦",
)
_NUMBER_TIME = re.compile(r"(?:\d+|[零一二三四五六七八九十百两半]+)\s*(?:个)?(?:小时|时辰|分钟|秒钟|年|月|日|天|时|点|分|秒|周|刻钟|刻|季|炷香|盏茶)|\d{1,2}[:：]\d{2}|\d{4}[-/]\d{1,2}[-/]\d{1,2}")
_DAYLIGHT_TIME = re.compile(r"天(?:色)?[，,\s]*(?:已经|快|完全|渐渐|慢慢|刚|还没有|还没|将要|将)?(?:蒙蒙|大)?(?:亮|黑)")


def is_time_expression(value: str) -> bool:
    return bool(value and (any(word in value for word in _TIME_WORDS)
                          or _NUMBER_TIME.search(value) or _DAYLIGHT_TIME.search(value)))


def is_deadline_duration(value: str) -> bool:
    """Remaining time until an outcome is not the scene's current time."""
    return bool(value and re.search(r"还有|还剩|剩余|剩下|剩(?:了)?", value)
                and re.search(r"(?:\d+|[零〇一二两三四五六七八九十百]+)(?:个)?(?:小时|分钟|秒|天|日|时辰)", value))


def is_recorded_message_time(value: str, quote: str) -> bool:
    """Identify a selected message/call timestamp, not a phone's live clock."""
    if not value or not quote:
        return False
    for match in re.finditer(re.escape(value), quote):
        before = quote[:match.start()]
        # A later explicit current-clock observation is a different value even
        # when the same source unit also mentions a message's earlier time.
        boundary = list(re.finditer(r"[。！？；;]|(?:又|再)(?:看|瞥|确认)|(?:手机|屏幕)(?:上)?(?:的)?当前时间", before))
        start = boundary[-1].start() if boundary else 0
        context = before[start:]
        after = quote[match.end():].split("。", 1)[0]
        if re.search(r"(?:短信|消息|通话记录|未接来电|来电记录)[^。！？；;]{0,60}(?:发送时间|时间(?:戳)?|显示|记录|发[于在])[^。！？；;]{0,16}$", context):
            return True
        if re.search(r"(?:短信|消息|来电)[^。！？；;]{0,20}(?:发送|收到|发来|接收)(?:于|在)?[^。！？；;]{0,12}$", context):
            return True
        if re.match(r"(?:的)?(?:未读)?(?:短信|消息|未接来电|来电记录)", after):
            return True
    return False
