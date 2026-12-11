"""同一发布快照中的经营日值与比较；按必要窗口读取，不逐日发SQL。"""

from collections import defaultdict
from dataclasses import replace
from datetime import timedelta
from fractions import Fraction

from app.modules.promotion.metrics import store_metrics

from .comparisons import compare_metrics, merge_windows, period_windows, previous_year
from .datasets import HISTORY_SPEC
from .detail_queries import (
    matched_refunds,
    promotion_shops,
    promotion_value,
    refund_totals,
    scoped_rows,
)
from .query import (
    PERFORMANCE_INPUTS,
    aggregate,
    days,
    meta,
    performance_inputs,
    ratio,
    selected_shops,
    total,
)
from .repository import read_snapshot, shop_daily_rows
from .source_policy import PROMOTION_CODES

PROMOTION_METRICS = {
    "promotion_spend": "spend",
    "promotion_ctr": "ctr",
    "promotion_roi": "roi",
}


def point(value, observed, expected, missing_state, numerator=None, denominator=1):
    """有值时标识实际覆盖；无值时保留该指标的原因。"""
    state = missing_state if value is None else "partial" if observed < expected else "observed"
    result = dict(value=value, state=state, observed=observed, expected=expected)
    if numerator is not None and denominator is not None and denominator > 0:
        result["_calculation"] = Fraction(numerator) / Fraction(denominator)
    return result


class PerformanceInputs:
    """单次快照读取必要区间；同一份日输入同时供日值与期间指标汇总。"""

    def __init__(self, snapshot, query, shops, windows):
        self.shops = shops
        self.sales = defaultdict(list)
        self.promotion = defaultdict(list)
        self.refunds = {}
        self.refund_connected = "shop_refunds" in snapshot["versions"]
        self.promotion_expected = sum(len(promotion_shops(code, shops)) for code in PROMOTION_CODES)
        self.promotion_connected = any(
            promotion_shops(code, shops)
            and (
                code in snapshot["versions"]
                or (code == PROMOTION_CODES[0] and HISTORY_SPEC.code in snapshot["versions"])
            )
            for code in PROMOTION_CODES
        )
        self.cache = {}
        for start, end in merge_windows(windows):
            scope = replace(query, date_from=start, date_to=end)
            for row in shop_daily_rows(snapshot, start, end, shops):
                self.sales[row["business_date"]].append(row)
            for row in scoped_rows(snapshot, "shop_refunds", scope, shops):
                self.refunds[row["shop_id"], row["business_date"]] = row
            for code in PROMOTION_CODES:
                for row in scoped_rows(snapshot, code, scope, promotion_shops(code, shops)):
                    self.promotion[row["business_date"]].append(row)

    def metrics(self, start, end):
        """按每期相容分子分母汇总八指标；覆盖按真实店铺/渠道日数计算。"""
        key = start, end
        if key in self.cache:
            return self.cache[key]
        dates = days(start, end)
        rows = [row for day in dates for row in self.sales[day]]
        daily = aggregate(rows, start, end, self.shops)
        expected = len(self.shops) * len(dates)
        metrics = {}
        for name in PERFORMANCE_INPUTS:
            observed = len(performance_inputs(rows, name))
            state = "zero_denominator" if observed else "field_null" if rows else "no_records"
            valid = performance_inputs(rows, name)
            fields = PERFORMANCE_INPUTS[name]
            metrics[name] = point(
                daily[name],
                observed,
                expected,
                state,
                total(valid, fields[0]),
                total(valid, fields[1]) if len(fields) == 2 else 1,
            )
        pairs = matched_refunds(rows, self.refunds)
        refund_state = (
            "not_connected"
            if not self.refund_connected
            else "no_records"
            if not rows
            else "zero_denominator"
            if pairs
            else "unmatched"
        )
        numerator, denominator = refund_totals(pairs)
        metrics["refund_rate"] = point(
            ratio(numerator, denominator),
            len(pairs),
            expected,
            refund_state,
            numerator,
            denominator,
        )
        promotion = store_metrics([row for day in dates for row in self.promotion[day]])
        for name, source in PROMOTION_METRICS.items():
            metric = promotion[source]
            state = {
                "no_records": "no_records" if self.promotion_connected else "not_connected",
                "zero_denominator": "zero_denominator",
            }.get(metric["status"], "field_null")
            metrics[name] = point(
                promotion_value(promotion, source, money=source == "spend"),
                int(metric["valid_rows"]),
                self.promotion_expected * len(dates),
                state,
                metric.get("numerator", metric["value"]),
                metric.get("denominator", 1),
            )
        self.cache[key] = metrics
        return metrics


def read_performance_trend(engine, query):
    """当前范围与必要历史在一个RR快照内比较；原值与既有经营卡同口径。"""
    with read_snapshot(engine, query.data_version) as snapshot:
        shops = selected_shops(query)
        dates = days(query.date_from, query.date_to)
        years = [value for day in dates if (value := previous_year(day)) is not None]
        periods = period_windows(query.date_from, query.date_to)
        windows = [window for window in periods.values() if window is not None]
        if years:
            windows.append((min(years), max(years)))
        inputs = PerformanceInputs(snapshot, query, shops, windows)
        points = []
        for day in dates:
            current = inputs.metrics(day, day)
            previous = day - timedelta(days=1)
            year = previous_year(day)
            mom = compare_metrics(current, inputs.metrics(previous, previous))
            yoy = compare_metrics(current, inputs.metrics(year, year) if year else None)
            points.append(
                dict(
                    date=day.isoformat(),
                    metrics={
                        key: {
                            field: metric[field]
                            for field in ("value", "state", "observed", "expected")
                        }
                        for key, metric in current.items()
                    },
                    comparison_dates=dict(mom=str(previous), yoy=str(year) if year else None),
                    comparisons={key: dict(mom=mom[key], yoy=yoy[key]) for key in current},
                )
            )
        current = inputs.metrics(query.date_from, query.date_to)
        changes = {
            kind: compare_metrics(
                current, inputs.metrics(*periods[kind]) if periods[kind] else None
            )
            for kind in ("mom", "yoy")
        }
        period_comparisons = {
            **{
                kind: dict(start=str(window[0]), end=str(window[1])) if window else None
                for kind, window in periods.items()
            },
            "metrics": {
                key: dict(mom=changes["mom"][key], yoy=changes["yoy"][key]) for key in current
            },
        }
        return dict(
            data=dict(points=points, period_comparisons=period_comparisons), meta=meta(snapshot)
        )
