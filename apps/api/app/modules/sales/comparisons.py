"""经营比较：日历映射和精确相对变化，不读来源、不将缺失视为零。"""

from datetime import timedelta
from fractions import Fraction


def previous_year(day):
    """返回去年同月同日；2月29日没有对应日时保留不可比。"""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return None


def merge_windows(windows):
    """合并重叠/相邻的必要读取区间，不读取两个窗口之间的无关历史。"""
    merged = []
    for start, end in sorted(windows):
        if merged and start <= merged[-1][1] + timedelta(days=1):
            merged[-1] = merged[-1][0], max(end, merged[-1][1])
        else:
            merged.append((start, end))
    return merged


def metric_change(current, previous):
    """接收同口径指标及覆盖，返回十进制相对变化；不足覆盖或零基数不算。"""
    old = previous.get("value") if previous else None
    current_exact = current.get("_calculation", Fraction(current["value"] or "0"))
    old_exact = previous.get("_calculation", Fraction(old or "0")) if previous else None
    state = (
        "unmatched_date"
        if previous is None
        else "current_missing"
        if current["value"] is None
        else "previous_missing"
        if old is None
        else "partial"
        if current["state"] != "observed" or previous["state"] != "observed"
        else "zero_baseline"
        if old_exact == 0
        else "observed"
    )
    change = None
    if state == "observed":
        exact = (current_exact - old_exact) / abs(old_exact)
        # 整数除法完成一次ROUND_HALF_UP，避免循环小数和Decimal上下文截断改变边界。
        scaled, remainder = divmod(abs(exact.numerator) * 10**12, exact.denominator)
        scaled += 2 * remainder >= exact.denominator
        integer, fraction = divmod(scaled, 10**12)
        sign = "-" if exact < 0 and scaled else ""
        change = f"{sign}{integer}.{fraction:012d}"
    return dict(previous_value=old, change_rate=change, state=state)


def compare_metrics(current, previous):
    """一次比较八指标；每项独立保留空值和覆盖原因。"""
    return {
        key: metric_change(value, previous.get(key) if previous else None)
        for key, value in current.items()
    }


def period_windows(start, end):
    """期间环比沿项目既有前一连续等长窗口；同比只接受逐日均可映射的区间。"""
    size = end - start + timedelta(days=1)
    year_days = [previous_year(start + timedelta(days=i)) for i in range(size.days)]
    return {
        "current": (start, end),
        "mom": (start - size, start - timedelta(days=1)),
        "yoy": (year_days[0], year_days[-1]) if all(year_days) else None,
    }
