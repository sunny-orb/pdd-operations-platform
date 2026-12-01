"""销售整页的固定范围和实际 PostgreSQL 回传形状。"""

import sqlalchemy as sa

from tests.test_sales_extended_api import params, publish, setup
from tests.test_sales_extended_sources import sample

pytest_plugins = ["tests.sales_pg_support"]


def test_six_shop_details_read_each_scoped_source_once(sales_pg, tmp_path):
    client = setup(sales_pg, tmp_path)
    code = "shop_channel_product_promotion"
    published = publish(sales_pg, tmp_path, code, [sample(code)])
    selection = params(client)
    reads = []

    def observe(conn, cursor, sql, values, context, many):
        if not isinstance(values, dict) or published.version_id not in values.values():
            return
        if "FROM public.shop_channel_promotion_daily" in sql and cursor.description:
            fields = {col.name for col in cursor.description}
            if "spend" in fields:
                reads.append((sql, fields))

    sa.event.listen(sales_pg, "after_cursor_execute", observe)
    try:
        response = client.get("/api/v1/sales/shops", params=selection)
    finally:
        sa.event.remove(sales_pg, "after_cursor_execute", observe)
    assert response.status_code == 200
    shops = response.json()["data"]["items"]
    assert len(shops) == 6
    assert next(r for r in shops if r["shop_id"] == "spigf")["promotion_spend"] == "10.20"
    assert len(reads) == 1
    statement, fields = reads[0]
    assert "business_date BETWEEN" in statement
    assert "source_row_key" not in fields


def test_independent_regions_do_not_transfer_shop_daily_measures(sales_pg, tmp_path):
    client = setup(sales_pg, tmp_path)
    selection = params(client)
    widths = []

    def observe(conn, cursor, sql, values, context, many):
        if "FROM public.shop_daily_facts" in sql and cursor.description:
            widths.append({col.name for col in cursor.description})

    sa.event.listen(sales_pg, "after_cursor_execute", observe)
    try:
        response = client.get("/api/v1/sales/regions", params=selection)
    finally:
        sa.event.remove(sales_pg, "after_cursor_execute", observe)
    assert response.status_code == 200
    assert response.json()["meta"]["observed_through"] == "2026-10-26"
    assert all("shop_revenue" not in fields for fields in widths)
