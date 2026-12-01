"""真实PG核对首页经营读取的结果、实际传输行数与普通明细契约。"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event

from app.modules.product_board.repository import snapshot as product_snapshot
from app.modules.product_board.repository import wire
from app.modules.product_board.source import normalize
from app.modules.product_board.storage import ProductBoardStore
from app.modules.promotion import query
from app.modules.promotion.diagnosis import diagnosis
from app.modules.promotion.repository import snapshot as promotion_snapshot
from tests.test_product_board_storage import candidate
from tests.test_promotion_api import publish_products
from tests.test_promotion_query_performance import promotion_row

pytest_plugins = ["tests.sales_pg_support"]


@pytest.fixture(params=[False, True], autouse=True)
def content_storage_mode(request, monkeypatch):
    monkeypatch.setenv("CONTENT_REUSE_ENABLED", str(request.param).lower())


@contextmanager
def reads_from(engine, table):
    """记录实际发给PG的查询；服务端游标执行时的rowcount尚不能统计传输行。"""
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if f"FROM public.{table}" in statement:
            queries.append((statement, parameters))

    event.listen(engine, "after_cursor_execute", capture)
    try:
        yield queries
    finally:
        event.remove(engine, "after_cursor_execute", capture)


def returned_rows(connection, statement, parameters):
    return connection.exec_driver_sql(
        f"SELECT count(*) FROM ({statement}) AS received", parameters
    ).scalar_one()


def test_product_risk_reads_one_row_per_full_identity_and_restores_originals(sales_pg, tmp_path):
    end, sources = candidate()
    start = end - timedelta(days=11)
    raw = [
        dict(
            z_id=f"{offset}-{product}",
            shop_id="663599807",
            shop_name='门店"A"😀',
            spu_id=product,
            spu_name=("新名" if offset % 2 else "旧名") if product == "123" else None,
            dt=str(end - timedelta(days=offset)),
            time_granularity="day",
            transaction_amount="123456789012345678901234567890.0000100" if offset % 2 else None,
            product_uv=9007199254740997,
            transaction_orders=0 if offset else None,
        )
        for offset in range(12)
        for product in ("123", "456")
    ]
    sources["product_daily"] = normalize("product_daily", raw, end)
    ProductBoardStore(sales_pg, tmp_path).run(lambda hb: (end, sources))
    fields = (
        "listing_id",
        "business_date",
        "source_shop_id",
        "source_shop_name",
        "source_product_id",
        "source_product_name",
        "visitors",
        "orders",
        "product_revenue",
    )
    with product_snapshot(sales_pg) as repo:
        expected = [{k: row[k] for k in fields} for row in repo.rows(start, end)]
        with reads_from(sales_pg, "read_product_daily_facts") as reads:
            actual = repo.rows(start, end, risk_only=True)
        assert wire(actual) == wire(expected)
        assert all(isinstance(row["visitors"], int) for row in actual)
        assert isinstance(actual[0]["product_revenue"], Decimal)
        assert len(reads) == 1 and returned_rows(repo.c, *reads[0]) == 3 < len(actual)


@pytest.fixture
def promotion_board(sales_pg, tmp_path):
    end = date(2026, 10, 27)
    base = promotion_row(end, "900", name='商品😀"修订"')
    rows = [
        dict(base, id="方式一", total_cost="0.00000100"),
        dict(base, id="方式二", total_cost=None, transaction_amount="3.00000"),
        dict(base, id="方式三", total_cost="0", transaction_count="1.75000"),
        promotion_row(end, "901", name="独立身份"),
        promotion_row(end - timedelta(days=1), "902", name="仅前期"),
        promotion_row(end - timedelta(days=6), "900", name="旧名"),
        promotion_row(end - timedelta(days=9), "900", name="旧名"),
        promotion_row(end - timedelta(days=12), "900", name="旧名"),
        promotion_row(end - timedelta(days=20), "903", name="固定覆盖范围独有"),
        promotion_row(end.replace(year=2025), "900", name="去年原名"),
        promotion_row(end.replace(year=2025), "904", name="仅去年"),
    ]
    publish_products(sales_pg, tmp_path, rows)
    return query.PromotionQuery(end, end, "product")


def test_unfiltered_coverage_returns_only_fixed_window_listing_ids(sales_pg, promotion_board):
    q = promotion_board
    with promotion_snapshot(sales_pg, "product") as repo:
        q.validate(repo)
        current = repo.rows_for_windows([(q.start, q.end)])
        with reads_from(sales_pg, "read_product_promotion_records") as reads:
            result = query.coverage(repo, q, current)
            assert result == query.coverage(repo, q, current)
        assert result["missing_count"] == 2
        assert [row["listing_id"] for row in result["missing"]] == sorted(
            row["listing_id"]
            for row in repo.identity_rows(repo.start, repo.end)
            if row["source_product_id"] in ("902", "903")
        )
        assert len(reads) == 1
        statement, parameters = reads[0]
        columns = repo.c.exec_driver_sql(
            f"SELECT * FROM ({statement}) AS received LIMIT 0", parameters
        ).keys()
        assert list(columns) == ["listing_id"] and returned_rows(repo.c, *reads[0]) == 4


@pytest.mark.parametrize("read", [query.overview, diagnosis])
def test_unfiltered_promotion_metrics_pack_duplicates_without_changing_results(
    sales_pg, promotion_board, read
):
    q = promotion_board
    # 样例全部属于同店；等价的显式筛选使用逐行读取，覆盖/历史口径与首页相同。
    with promotion_snapshot(sales_pg, "product") as repo:
        expected = read(repo, replace(q, shop="663599807"))
    with promotion_snapshot(sales_pg, "product") as repo:
        with reads_from(sales_pg, "read_product_promotion_records") as reads:
            actual = read(repo, q)
        assert wire(actual) == wire(expected)
        if read is query.overview:
            assert actual["current_record_count"] == "4"
            assert actual["metrics"]["spend"]["value"] == Decimal("1.00000100")
            assert actual["metrics"]["spend"]["previous"] == Decimal(1)
            assert actual["series"][0]["previous"]["spend"]["value"] == Decimal(1)
            # 本期两种身份、去年同款的另一原名，前期一个独有商品。
            expected_groups = [3, 1]
        else:
            assert actual["overall"]["current_record_count"] == "6"
            assert actual["overall"]["previous_record_count"] == "2"
            expected_groups = [4]
        metric_reads = [(sql, args) for sql, args in reads if "spend" in sql]
        assert [returned_rows(repo.c, *args) for args in metric_reads] == expected_groups


def test_promotion_metric_rows_preserve_source_order_amount_scale_and_nulls(
    sales_pg, promotion_board
):
    q = promotion_board
    windows = [(q.end - timedelta(days=13), q.end), (q.end, q.end)]
    with promotion_snapshot(sales_pg, "product") as repo:
        ordinary = repo.rows_for_windows(windows)
        assert len({row["id"] for row in ordinary}) == len(ordinary) == 8
        assert len({row["source_row_key"] for row in ordinary}) == 8
        assert all(
            row["dataset_version_id"] == repo.versions["product_promotion"]["id"]
            and row["period_start"] == row["date"]
            for row in ordinary
        )
        storage_fields = {"id", "dataset_version_id", "source_row_key", "period_start"}
        expected = [{k: v for k, v in row.items() if k not in storage_fields} for row in ordinary]
        packed = repo.rows_for_windows(windows, metrics_only=True)
        assert wire(packed) == wire(expected)
        assert all(isinstance(row["spend"], Decimal) for row in packed if row["spend"] is not None)
