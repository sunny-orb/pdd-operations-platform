"""商品经营与推广的只读传输投影，保留查询窗内每条来源事实。"""

from datetime import date, timedelta

import sqlalchemy as sa

from app.db.connection import fact_mappings

_IDENTITY = (
    "listing_id",
    "source_shop_id",
    "source_shop_name",
    "source_product_id",
    "source_product_name",
)
_DATE_ORIGIN = date(2000, 1, 1)


def grouped_listing_facts(connection, *, table, day, day_key, measures, order, where, params):
    """按完整身份传输PG类型数组，按原查询顺序还原日期、数值和NULL。

    表、列、排序与谓词由仓储固定，版本、窗口与筛选值使用绑定参数。
    名称修订分别成组，同身份同日的多条记录也各自占一个位置。
    """
    identity = ",".join(_IDENTITY)
    arrays = ",".join(f"array_agg({key} ORDER BY position) AS {key}" for key in measures)
    statement = sa.text(
        f"SELECT {identity},array_agg(position ORDER BY position) AS positions,"
        f"array_agg(day_offset ORDER BY position) AS days,{arrays} FROM ("
        f"SELECT {identity},{','.join(measures)},{day} - :date_origin AS day_offset,"
        f"row_number() OVER (ORDER BY {order}) AS position "
        f"FROM public.{table} WHERE {where}) AS selected GROUP BY {identity}"
    )
    rows = []
    for group in fact_mappings(connection, statement, dict(params, date_origin=_DATE_ORIGIN)):
        common = {key: group[key] for key in _IDENTITY}
        columns = [group[key] for key in measures]
        for position, day_offset, *values in zip(
            group["positions"], group["days"], *columns, strict=True
        ):
            if position > len(rows):
                rows.extend([None] * (position - len(rows)))
            rows[position - 1] = {
                **common,
                day_key: _DATE_ORIGIN + timedelta(days=day_offset),
                **dict(zip(measures, values, strict=True)),
            }
    return rows
