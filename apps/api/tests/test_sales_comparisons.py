"""经营日比较的真实PG反例：不是首日定基、缺值不补零。"""

from datetime import date

from test_sales_extended_api import params, setup
from test_sales_source import raw_row

from app.modules.sales.contracts import ReadWindow
from app.modules.sales.normalization import normalize_shop_daily
from app.modules.sales.source_policy import SHOPS
from app.modules.sales.storage import ShopDailyStore

pytest_plugins = ["sales_pg_support"]


def publish_days(pg, tmp_path, values):
    window = ReadWindow(date(2026, 2, 1), date(2026, 10, 27), tuple(SHOPS))
    rows = [
        raw_row(
            id="0001" if day == "2026-10-26" else str(i),
            dt=day,
            metrics={
                "成交金额": revenue,
                "店铺访客数": visits,
                "成交买家数": buyers,
                "成交订单数": buyers,
            },
        )
        for i, (day, revenue, visits, buyers) in enumerate(values)
    ]
    ShopDailyStore(pg, archive_root=tmp_path / "daily", approved=window).publish_candidate(
        normalize_shop_daily(rows, window)
    )


def test_daily_comparisons_read_before_selected_start_and_keep_real_zero(sales_pg, tmp_path):
    client = setup(sales_pg, tmp_path)
    publish_days(
        sales_pg,
        tmp_path,
        [
            ("2026-10-25", "100", "100", "5"),
            ("2026-10-26", "150", "100", "6"),
            ("2026-10-27", "0", "0", "0"),
        ],
    )
    response = client.get(
        "/api/v1/sales/performance/trend", params={**params(client), "shop_id": "spigf"}
    )
    assert response.status_code == 200, response.text
    first, second = response.json()["data"]["points"]
    assert first["comparison_dates"] == {"mom": "2026-10-25", "yoy": "2025-10-26"}
    assert first["comparisons"]["shop_revenue"]["mom"] == {
        "previous_value": "100.00",
        "change_rate": "0.500000000000",
        "state": "observed",
    }
    assert first["comparisons"]["buyer_conversion"]["mom"]["change_rate"] == "0.200000000000"
    assert first["comparisons"]["shop_revenue"]["yoy"]["change_rate"] is None
    assert first["comparisons"]["shop_revenue"]["yoy"]["state"] == "previous_missing"
    assert second["comparisons"]["shop_revenue"]["mom"]["change_rate"] == "-1.000000000000"
    assert second["comparisons"]["buyer_conversion"]["mom"]["change_rate"] is None


def test_daily_comparisons_do_not_treat_zero_base_or_partial_coverage_as_growth(sales_pg, tmp_path):
    client = setup(sales_pg, tmp_path)
    publish_days(
        sales_pg,
        tmp_path,
        [
            ("2026-10-25", "0", "100", "5"),
            ("2026-10-26", "150", "100", "6"),
        ],
    )
    query = {**params(client), "date_to": "2026-10-26"}
    one = client.get(
        "/api/v1/sales/performance/trend", params={**query, "shop_id": "spigf"}
    ).json()["data"]["points"][0]
    assert one["comparisons"]["shop_revenue"]["mom"]["change_rate"] is None
    assert one["comparisons"]["shop_revenue"]["mom"]["state"] == "zero_baseline"
    all_shops = client.get("/api/v1/sales/performance/trend", params=query).json()["data"][
        "points"
    ][0]
    assert all_shops["comparisons"]["shop_revenue"]["mom"]["change_rate"] is None
    assert all_shops["comparisons"]["shop_revenue"]["mom"]["state"] == "partial"


def test_daily_yoy_uses_existing_previous_year_promotion_rows(sales_pg, tmp_path):
    from test_sales_extended_sources import sample

    from app.modules.sales.contracts import PromotionReadWindow
    from app.modules.sales.datasets import SPECS
    from app.modules.sales.source_normalization import normalize_source

    client = setup(sales_pg, tmp_path)
    code = "shop_channel_product_promotion"
    window = PromotionReadWindow(date(2025, 2, 1), date(2026, 10, 27), tuple(SHOPS))
    rows = [
        sample(
            code,
            id=day,
            dt=day,
            shop_id="799193231",
            shop_name=SHOPS["799193231"][1],
            metrics={"总花费(元)": spend, "交易额(元)": "80", "曝光量": "100", "点击量": "10"},
        )
        for day, spend in [("2025-10-26", "10"), ("2026-10-25", "5"), ("2026-10-26", "20")]
    ]
    ShopDailyStore(
        sales_pg, archive_root=tmp_path / code, approved=window, spec=SPECS[code]
    ).publish_candidate(normalize_source(code, rows, window))
    response = client.get(
        "/api/v1/sales/performance/trend",
        params={
            **params(client),
            "date_to": "2026-10-26",
            "shop_id": "spihw",
        },
    )
    assert response.status_code == 200, response.text
    point = response.json()["data"]["points"][0]
    assert point["comparisons"]["promotion_spend"]["yoy"] == {
        "previous_value": "10.00",
        "change_rate": "1.000000000000",
        "state": "observed",
    }
    assert point["comparisons"]["promotion_spend"]["mom"]["change_rate"] == "3.000000000000"
    assert point["comparisons"]["promotion_roi"]["yoy"]["change_rate"] == "-0.500000000000"


def test_calendar_mapping_keeps_leap_day_unmatched_and_merges_only_needed_ranges():
    from app.modules.sales.comparisons import merge_windows, previous_year

    assert previous_year(date(2024, 2, 29)) is None
    assert previous_year(date(2026, 1, 1)) == date(2025, 1, 1)
    assert merge_windows(
        [
            (date(2026, 12, 1), date(2026, 12, 9)),
            (date(2026, 11, 30), date(2026, 12, 8)),
            (date(2025, 12, 1), date(2025, 12, 9)),
        ]
    ) == [
        (date(2025, 12, 1), date(2025, 12, 9)),
        (date(2026, 11, 30), date(2026, 12, 9)),
    ]


def test_trend_does_not_treat_other_shops_channel_as_connected(sales_pg, tmp_path):
    from test_sales_extended_api import publish
    from test_sales_extended_sources import sample

    client = setup(sales_pg, tmp_path)
    publish(sales_pg, tmp_path, "shop_channel_star_shop", [sample("shop_channel_star_shop")])
    response = client.get(
        "/api/v1/sales/performance/trend",
        params={
            **params(client),
            "date_to": "2026-10-26",
            "shop_id": "spihw",
        },
    )
    assert response.status_code == 200, response.text
    value = response.json()["data"]["points"][0]["metrics"]["promotion_spend"]
    assert value["state"] == "not_connected"


def test_period_comparison_uses_previous_equal_window_and_ratio_of_totals(sales_pg, tmp_path):
    from test_sales_extended_api import publish
    from test_sales_extended_sources import sample

    client = setup(sales_pg, tmp_path)
    publish_days(
        sales_pg,
        tmp_path,
        [
            ("2026-10-24", "100", "100", "1"),
            ("2026-10-25", "100", "900", "9"),
            ("2026-10-26", "300", "300", "30"),
            ("2026-10-27", "0", "100", "10"),
        ],
    )
    publish(
        sales_pg,
        tmp_path,
        "shop_refunds",
        [
            sample(
                "shop_refunds",
                record_id=day,
                **{"日期": day + "T00:00:00+08:00", "统计退款金额": amount},
            )
            for day, amount in [
                ("2026-10-24", "10"),
                ("2026-10-25", "10"),
                ("2026-10-26", "30"),
                ("2026-10-27", "0"),
            ]
        ],
    )
    query = {**params(client), "shop_id": "spigf"}
    response = client.get("/api/v1/sales/performance/trend", params=query)
    assert response.status_code == 200, response.text
    period = response.json()["data"]["period_comparisons"]
    assert period["current"] == {"start": "2026-10-26", "end": "2026-10-27"}
    assert period["mom"] == {"start": "2026-10-24", "end": "2026-10-25"}
    assert period["yoy"] == {"start": "2025-10-26", "end": "2025-10-27"}
    assert period["metrics"]["shop_revenue"]["mom"]["change_rate"] == "0.500000000000"
    assert period["metrics"]["buyer_conversion"]["mom"]["previous_value"] == "0.010000000000"
    assert period["metrics"]["buyer_conversion"]["mom"]["change_rate"] == "9.000000000000"
    assert period["metrics"]["aov"]["mom"]["change_rate"] == "-0.625000000000"
    assert period["metrics"]["refund_rate"]["mom"]["change_rate"] == "0.000000000000"
    assert period["metrics"]["shop_revenue"]["yoy"]["change_rate"] is None
    # 原八卡业务值仍与同一期聚合一致，不能把日变化率加总。
    cards = client.get("/api/v1/sales/performance", params=query).json()["data"]
    assert cards["buyer_conversion"] == "0.100000000000"
    assert cards["refund_rate"] == "0.100000000000"


def test_day_and_period_changes_use_unrounded_ratio_inputs(sales_pg, tmp_path):
    """2/3到11/16精确增长3.125%，不能先舍入比率导致页面少报0.01%。"""
    client = setup(sales_pg, tmp_path)
    publish_days(
        sales_pg,
        tmp_path,
        [
            ("2026-10-25", "100", "3", "2"),
            ("2026-10-26", "100", "16", "11"),
        ],
    )
    response = client.get(
        "/api/v1/sales/performance/trend",
        params={
            **params(client),
            "date_to": "2026-10-26",
            "shop_id": "spigf",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (
        data["points"][0]["comparisons"]["buyer_conversion"]["mom"]["change_rate"]
        == "0.031250000000"
    )
    assert (
        data["period_comparisons"]["metrics"]["buyer_conversion"]["mom"]["change_rate"]
        == "0.031250000000"
    )
