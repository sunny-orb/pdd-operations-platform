"""花费字段改名必须通过真实解析/发布边界，不以日期和行数冒充金额恢复。"""

import json
from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.connectors.sales_sources import SalesSourceReader
from app.modules.sales.contracts import PromotionReadWindow, SalesError
from app.modules.sales.datasets import SPECS
from app.modules.sales.source_policy import SHOPS

pytest_plugins = ["sales_pg_support"]
CODE = "shop_channel_product_promotion"
WINDOW = PromotionReadWindow(date(2026, 12, 3), date(2026, 12, 3), tuple(SHOPS))


def source_candidate(cost_fields, window=WINDOW):
    """只替代网络游标；双读、JSON解码、必要投影和实际归一均执行生产代码。"""
    metrics = {"交易额(元)": "40.00", "点击量": "20", "曝光量": "100", **cost_fields}

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def execute(self, _sql, _params):
            return None

        def fetchall(self):
            return [
                dict(
                    id=f"source-day-{window.start}",
                    dt=str(window.start),
                    time_granularity="day",
                    shop_id="663599807",
                    shop_name=SHOPS["663599807"][1],
                    updated_at="2026-12-04 06:00:00",
                    json_data=json.dumps(metrics),
                )
            ]

    class Connection:
        def cursor(self):
            return Cursor()

    reader = SalesSourceReader.for_test(None)
    reader.connection = Connection()
    reader.retry_budget = None
    reader.scan = reader._scan
    return reader.read_stable(CODE, window)


@pytest.mark.parametrize(
    "fields,want",
    [
        ({"总花费(元)": "10.20"}, Decimal("10.20")),
        ({"花费(元)": "10.20"}, Decimal("10.20")),
        ({"花费(元)": "0"}, Decimal("0")),
        ({"总花费(元)": None, "花费(元)": "0"}, Decimal("0")),
        ({"总花费(元)": "--", "花费(元)": "10.20"}, Decimal("10.20")),
        ({"总花费(元)": "10.2", "花费(元)": "10.20"}, Decimal("10.20")),
        ({"花费(元)": None}, None),
    ],
)
def test_known_source_spend_names_keep_amount_zero_and_explicit_null(fields, want):
    candidate = source_candidate(fields)
    assert candidate.rows[0]["spend"] == want
    assert candidate.rows[0]["attributed_revenue"] == Decimal("40.00")


def test_conflicting_source_spend_names_are_not_arbitrarily_selected():
    with pytest.raises(SalesError, match="SOURCE_PROMOTION_SPEND_CONFLICT"):
        source_candidate({"总花费(元)": "10.20", "花费(元)": "10.21"})


def test_another_field_rename_fails_instead_of_publishing_empty_spend():
    with pytest.raises(SalesError, match="SOURCE_PROMOTION_SPEND_SCHEMA_CHANGED"):
        source_candidate({"消耗(元)": "10.20"})


@pytest.mark.parametrize("value", ["invalid", "NaN", True, "-1"])
def test_invalid_new_source_spend_is_not_treated_as_missing(value):
    with pytest.raises(SalesError, match="SOURCE_NUMERIC_INVALID"):
        source_candidate({"花费(元)": value})


def test_corrected_spend_publishes_and_replays_without_losing_history(sales_pg, tmp_path):
    from app.modules.sales.archive_replay import restore_candidate
    from app.modules.sales.storage import ShopDailyStore
    from tests.test_promotion_api import client_for

    store = ShopDailyStore(sales_pg, archive_root=tmp_path, approved=WINDOW, spec=SPECS[CODE])
    old = store.publish_candidate(source_candidate({"总花费(元)": None}))
    restored = source_candidate({"花费(元)": "10.00"})
    fixed = store.publish_candidate(restored)
    assert old.version_id != fixed.version_id
    assert store.publish_candidate(restored).version_id == fixed.version_id
    assert restore_candidate(tmp_path / fixed.version_id).fingerprint == restored.fingerprint
    with sales_pg.connect() as c:
        amounts = c.execute(
            sa.text(
                "SELECT dataset_version_id,spend FROM shop_channel_promotion_daily "
                "ORDER BY spend NULLS FIRST"
            )
        ).all()
        assert amounts == [(old.version_id, None), (fixed.version_id, Decimal("10.00"))]
    with client_for(sales_pg) as client:
        meta = client.get("/api/v1/promotion/meta", params={"mode": "store"}).json()
        response = client.get(
            "/api/v1/promotion/overview",
            params=dict(
                mode="store",
                shop_id="663599807",
                channel="product_promotion",
                date_from="2026-12-03",
                date_to="2026-12-03",
                data_version=meta["meta"]["data_version"],
            ),
        )
        assert response.status_code == 200, response.text
        metrics = response.json()["data"]["metrics"]
        assert metrics["spend"]["value"] == "10.00"
        assert Decimal(metrics["roi"]["value"]) == Decimal("4")
        assert Decimal(metrics["cpc"]["value"]) == Decimal("0.5")


def test_targeted_old_day_repair_replaces_null_and_keeps_other_day(sales_pg, tmp_path):
    from app.modules.sales.source_normalization import normalize_source
    from app.modules.sales.storage import ShopDailyStore
    from app.modules.sales.window_incremental import receive_sales_window

    day5 = PromotionReadWindow(date(2026, 12, 5), date(2026, 12, 5), tuple(SHOPS))
    day8 = PromotionReadWindow(date(2026, 12, 8), date(2026, 12, 8), tuple(SHOPS))
    approved = PromotionReadWindow(WINDOW.start, day8.end, tuple(SHOPS))
    baseline_rows = [
        *source_candidate({"总花费(元)": None}).raw_rows,
        *source_candidate({"总花费(元)": "15.00"}, day5).raw_rows,
        *source_candidate({"总花费(元)": "20.00"}, day8).raw_rows,
    ]
    store = ShopDailyStore(sales_pg, archive_root=tmp_path, approved=approved, spec=SPECS[CODE])
    old = store.publish_candidate(normalize_source(CODE, baseline_rows, approved))

    windows = []

    def read(window):
        windows.append((window.start, window.end))
        return source_candidate(
            {"花费(元)": "10.00" if window.start == WINDOW.start else "20.00"}, window
        )

    fixed = store.run(
        lambda hb: receive_sales_window(store, read, heartbeat=hb, repair_dates=(WINDOW.start,))
    )
    assert windows == [(WINDOW.start, WINDOW.end), (day8.start, day8.end)]
    with sales_pg.connect() as c:
        rows = c.execute(
            sa.text(
                "SELECT business_date,spend FROM shop_channel_promotion_daily "
                "WHERE dataset_version_id=:version ORDER BY business_date"
            ),
            {"version": fixed.version_id},
        ).all()
        assert rows == [
            (WINDOW.start, Decimal("10.00")),
            (day5.end, Decimal("15.00")),
            (day8.end, Decimal("20.00")),
        ]
        assert (
            c.scalar(
                sa.text(
                    "SELECT spend FROM shop_channel_promotion_daily "
                    "WHERE dataset_version_id=:version AND business_date=:day"
                ),
                {"version": old.version_id, "day": WINDOW.start},
            )
            is None
        )
    archives = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    repeated = store.run(
        lambda hb: receive_sales_window(store, read, heartbeat=hb, repair_dates=(WINDOW.start,))
    )
    assert repeated.version_id == fixed.version_id
    assert windows[2:] == [(WINDOW.start, WINDOW.end), (day8.start, day8.end)]
    assert {
        p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()
    } == archives
