"""将明确的 GMV 估算期间转换为上海日历上的含首尾日期。"""

import re
from calendar import monthrange
from datetime import date, timedelta

_DAY = timedelta(days=1)
_FULL_DAY_TEXT = (
    r"(?<!\d)(?:(?:\d{4}年|今年|明年|去年)?\d{1,2}月\d{1,2}(?:日|号)?"
    r"|\d{4}[-/.]\d{1,2}[-/.]\d{1,2})(?!\d)"
)
_DAY_TEXT = rf"(?:{_FULL_DAY_TEXT}|(?<!\d)\d{{1,2}}[日号])"
_FULL_DAY = re.compile(_FULL_DAY_TEXT)
_ACCUMULATE = re.compile(rf"(?:截至|截止(?:到|至)?|到|至)(?P<end>{_DAY_TEXT})(?!\d)")
_REL_DAY = dict(今天=0, 今日=0, 明天=1, 明日=1, 后天=2, 昨天=-1, 昨日=-1, 前天=-2)
_REL_WEEK = dict(本周=0, 这周=0, 这个星期=0, 下周=1, 下星期=1, 上周=-1, 上星期=-1)
_QUARTER = re.compile(r"(?:(\d{4})年|(今年|明年|去年))?(?:第)?([1-4一二三四])季(?:度|末)")
_WEEKDAY = re.compile(rf"({'|'.join(_REL_WEEK)})([一二三四五六日天末])?")
_REL_QUARTER = re.compile(r"(本|这|下|上)(?:个)?季度")
_YEAR = re.compile(r"(?:(\d{4})年|今年|明年|去年|全年|年底)(?!\d)")
_FUTURE = re.compile(
    r"(?:未来|接下来|往后)(?:的)?(\d{1,3}|[一二两三四五六七八九十]{1,3})(天|日|周|星期|(?:个)?月)"
)
_REL = rf"(?:{'|'.join(_REL_DAY)}|{_WEEKDAY.pattern}|周[一二三四五六日天])"
_ENDPOINT = rf"(?:{_DAY_TEXT}|{_REL})"
_SPAN = re.compile(rf"(?P<start>{_ENDPOINT})(?:至|到|[-—–~～])(?P<end>{_ENDPOINT})")
_FOLLOW_PERIOD = re.compile(
    rf"(?:那|换成|改成|再算)?(?:{_REL}|{_DAY_TEXT}|{_FUTURE.pattern}|"
    r"(?:本|这|下|上|下个|上个)月|(?:\d{4}年)?(?:1[0-2]|0?[1-9])月|"
    rf"{_SPAN.pattern}|{_QUARTER.pattern}|{_YEAR.pattern})(?:的|呢|怎么样|能到多少|有多少)?[？?。]?"
)


def is_forecast_period_followup(text: str) -> bool:
    return bool(_FOLLOW_PERIOD.fullmatch(text))


def _month_end(month: date) -> date:
    return month.replace(day=monthrange(month.year, month.month)[1])


def _week_day(weekday, start):
    return start + timedelta(days="一二三四五六日".index(weekday.replace("天", "日")))


def _named_day(text: str, anchor: date, today: date) -> date:
    if text in _REL_DAY:
        return today + timedelta(days=_REL_DAY[text])
    if week := _WEEKDAY.fullmatch(text):
        if not week[2] or week[2] == "末":
            raise ValueError("range endpoint must specify a day")
        monday = today + timedelta(days=7 * _REL_WEEK[week[1]] - today.weekday())
        return _week_day(week[2], monday)
    if re.fullmatch(r"周[一二三四五六日天]", text):
        return _week_day(text[-1], anchor - timedelta(days=anchor.weekday()))
    parts = [int(part) for part in re.findall(r"\d+", text)]
    if len(parts) == 1:
        return anchor.replace(day=parts[0])
    if len(parts) == 2:
        if text.startswith(("今年", "明年", "去年")):
            year = today.year + text.startswith("明年") - text.startswith("去年")
        else:
            year = anchor.year
        return date(year, *parts)
    return date(*parts)


def _explicit_window(text: str, month: date, today: date) -> tuple[date, date] | None:
    from .chat import recent_days

    if span := _SPAN.search(text):
        start = _named_day(span["start"], month, today)
        end = _named_day(span["end"], start, today)
        if end < start and start.month == 12 and end.month == 1 and re.match(r"0?1月", span["end"]):
            end = end.replace(year=end.year + 1)
        return start, end
    if re.search(
        rf"{_ENDPOINT}(?:和|与|以及|及|、|到|至|[-—–~～])(?:{_ENDPOINT}|\d|周)", text
    ) or re.search(r"半个月|月初|月中|上旬|中旬|下旬|(?:前|后)\d+个?月", text):
        raise ValueError("unclear range")
    if quarter := _REL_QUARTER.search(text):
        offset = {"本": 0, "这": 0, "下": 1, "上": -1}[quarter[1]]
        year, relative_month = divmod(today.year * 12 + ((today.month - 1) // 3 + offset) * 3, 12)
        start = date(year, relative_month + 1, 1)
        return start, _month_end(start.replace(month=start.month + 2))
    if quarter := _QUARTER.search(text):
        number = int(quarter[3]) if quarter[3].isascii() else "一二三四".index(quarter[3]) + 1
        year = (
            int(quarter[1])
            if quarter[1]
            else today.year + (quarter[2] == "明年") - (quarter[2] == "去年")
        )
        start = date(year, 3 * number - 2, 1)
        return start, _month_end(start.replace(month=start.month + 2))
    if future := _FUTURE.search(text):
        count = recent_days("近" + future[1] + future[2])
        if count is None or count < 1:
            raise ValueError("invalid duration")
        start = today + _DAY
        if future[2].endswith("月"):
            year, month = divmod(start.year * 12 + start.month - 1 + count // 30, 12)
            day = min(start.day, monthrange(year, month + 1)[1])
            return start, date(year, month + 1, day) - _DAY
        return start, today + timedelta(days=count)
    if week := _WEEKDAY.search(text):
        start = today + timedelta(days=7 * _REL_WEEK[week[1]] - today.weekday())
        weekday = week[2]
        if weekday == "末":
            return start + timedelta(days=5), start + timedelta(days=6)
        if weekday:
            day = _week_day(weekday, start)
            return day, day
        return start, start + timedelta(days=6)
    day = _FULL_DAY.search(text)
    if not day:
        day = re.search(r"(?<!\d)\d{1,2}号|(?:到|至|(?:上|本|下|这)个?月)\d{1,2}日", text)
    if not day and is_forecast_period_followup(text):
        day = re.search(r"(?<!\d)\d{1,2}日", text)
    relative = re.search("|".join(_REL_DAY), text)
    if day or relative:
        end = (
            _named_day(day[0], month, today)
            if day
            else today + timedelta(days=_REL_DAY[relative[0]])
        )
        cumulative = (
            "累计" in text
            or bool(_ACCUMULATE.search(text))
            or bool(relative and re.search(r"(?:到|至)" + relative[0], text))
        )
        return (end.replace(day=1) if cumulative else end), end
    if year := _YEAR.search(text):
        # 月份仍交由月度查询处理，避免把“2027年3月”解释成全年。
        if not re.search(r"\d月|本月|下月|上月|这个月", text):
            value = (
                int(year[1]) if year[1] else today.year + (year[0] == "明年") - (year[0] == "去年")
            )
            return date(value, 1, 1), date(value, 12, 31)
    if month > today.replace(day=1):
        return month, _month_end(month)
    return None


def forecast_window(text: str, selected_month: str | None, today: date) -> tuple[date, date] | None:
    """识别试算期间。单月正式预测仍由原月度计算负责。"""
    from .chat import Clarify

    text = re.sub(r"\s+", "", text)
    # 省略基准月份时按上海当前月份解释日号。
    month = date.fromisoformat(selected_month + "-01") if selected_month else today.replace(day=1)
    try:
        standalone = re.search(r"(?:(\d{4})年)?(?<!\d)(1[0-2]|0?[1-9])月(?!\d)", text)
        if iso_month := re.search(r"(?<![-\d])(\d{4})-(0[1-9]|1[0-2])(?![-\d])", text):
            month = date(int(iso_month[1]), int(iso_month[2]), 1)
        elif standalone:
            year = int(standalone[1] or today.year)
            if standalone[1] is None:
                year += ("明年" in text) - ("去年" in text)
            month = date(year, int(standalone[2]), 1)
        elif re.search(r"下个?月", text):
            month = (_month_end(today) + _DAY).replace(day=1)
        elif re.search(r"上个?月", text):
            month = (today.replace(day=1) - _DAY).replace(day=1)
        elif re.search(r"本月|当月|这个月|这月", text):
            month = today.replace(day=1)
        if not _SPAN.search(text) and re.search(
            r"(?:\d月|下个?月|上个?月|本月)(?:和|与|及|、|以及|到|至)(?:\d{4}年)?"
            r"(?:\d{1,2}月|下个?月|上个?月|本月)",
            text,
        ):
            raise Clarify("请指定一个月份，或写明一个起止日期区间。")
        window = _explicit_window(text, month, today)
        if window and not 0 <= (window[1] - window[0]).days < 366:
            raise ValueError("invalid range")
        return window
    except (ValueError, OverflowError) as exc:
        raise Clarify("请确认预测的起止日期，日期应有效且单次区间不超过一年。") from exc
