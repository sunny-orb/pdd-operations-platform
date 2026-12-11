"""M3其余数仓来源：固定列、串行分页、完整双读，DOUBLE由原协议文本转Decimal。"""

import json
from datetime import timedelta
from decimal import Decimal

import pymysql
from pymysql.constants import FIELD_TYPE

from app.connectors.retry import RetryBudget, execute_read
from app.modules.sales.contracts import SalesError
from app.modules.sales.datasets import (
    PRODUCT_REGION_SOURCE_MAX_ROWS,
    PROMOTION_METRICS,
    SOURCE_MAX_ROWS,
    SOURCE_PAGE_SIZE,
    SPECS,
)
from app.modules.sales.source_normalization import numeric
from app.modules.sales.source_policy import MAX_ATTEMPTS, validate_read_window
from app.modules.sales.window_incremental import normalize_sales_window
from app.modules.source_read_policy import read_spans

PROMOTION_SPEND_KEYS = ("总花费(元)", "花费(元)")


def promotion_metrics(data):
    """同源JSON→既有必要投影；同义花费只取一次，缺键/冲突拒绝，零和NULL保留。"""
    if not any(key in data for key in PROMOTION_SPEND_KEYS):
        raise SalesError("SOURCE_PROMOTION_SPEND_SCHEMA_CHANGED")
    values = [(data[key], numeric(data[key])) for key in PROMOTION_SPEND_KEYS if key in data]
    valid = [(raw, value) for raw, value in values if value is not None]
    if len({value for _, value in valid}) > 1:
        raise SalesError("SOURCE_PROMOTION_SPEND_CONFLICT")
    projected = {key: data.get(key) for key in PROMOTION_METRICS}
    # 保留既有归档投影与解释器；更名只改变来源键，不改变金额或已有空值规则。
    projected[PROMOTION_SPEND_KEYS[0]] = valid[0][0] if valid else None
    return projected


class SalesSourceReader:
    def __init__(self, *, password, heartbeat=lambda: None):
        converters = pymysql.converters.conversions.copy()
        converters.update({FIELD_TYPE.DOUBLE: Decimal, FIELD_TYPE.FLOAT: Decimal})
        self.connection = pymysql.connect(
            host="14.103.40.80",
            port=9030,
            user="ro",
            password=password,
            database="cubeappdata",
            charset="utf8mb4",
            autocommit=True,
            connect_timeout=8,
            read_timeout=25,
            write_timeout=8,
            conv=converters,
            cursorclass=pymysql.cursors.DictCursor,
        )
        self.heartbeat = heartbeat
        self.retry_budget = RetryBudget()
        self.scan = self._scan

    @classmethod
    def for_test(cls, scan):
        reader = cls.__new__(cls)
        reader.scan, reader.heartbeat = scan, lambda: None
        return reader

    def close(self):
        self.connection.close()

    def _scan(self, spec, window):
        max_rows = (
            PRODUCT_REGION_SOURCE_MAX_ROWS if spec.code == "product_regions" else SOURCE_MAX_ROWS
        )
        rows = []
        for start, last in read_spans(window.start, window.end):
            stop = last + timedelta(days=1)
            offset, received = 0, 0
            while True:
                self.heartbeat()
                with self.connection.cursor() as cursor:
                    placeholders = ",".join(["%s"] * len(spec.shop_ids))
                    execute_read(
                        cursor,
                        f"SELECT {','.join(spec.columns)} FROM `{spec.source_table}` WHERE "
                        f"shop_id IN ({placeholders}) AND time_granularity=%s AND dt>=%s AND dt<%s "
                        "ORDER BY dt,shop_id,id LIMIT %s OFFSET %s",
                        (*spec.shop_ids, "day", start, stop, SOURCE_PAGE_SIZE, offset),
                        self.retry_budget,
                        self.heartbeat,
                    )
                    page = cursor.fetchall()
                received += len(page)
                if received > max_rows:
                    raise SalesError("SOURCE_ROW_LIMIT")
                for row in page:
                    if "json_data" in row:
                        try:
                            data = json.loads(row.pop("json_data"), parse_float=Decimal)
                            if not isinstance(data, dict):
                                raise ValueError
                        except (ValueError, TypeError) as exc:
                            raise SalesError("SOURCE_JSON_INVALID") from exc
                        row["metrics"] = (
                            promotion_metrics(data)
                            if spec.code == "shop_channel_product_promotion"
                            else {key: data.get(key) for key in PROMOTION_METRICS}
                        )
                    rows.append(row)
                if len(page) < SOURCE_PAGE_SIZE:
                    break
                offset += SOURCE_PAGE_SIZE
        return rows

    def read_stable(self, code, window, *, allow_empty=False):
        validate_read_window(window, code)
        spec = SPECS[code]
        if spec.source_system != "warehouse":
            raise SalesError("SOURCE_READER_MISMATCH")
        for _ in range(MAX_ATTEMPTS):
            before = normalize_sales_window(
                code, self.scan(spec, window), window, self.heartbeat, allow_empty=allow_empty
            ).fingerprint
            after = normalize_sales_window(
                code, self.scan(spec, window), window, self.heartbeat, allow_empty=allow_empty
            )
            if before == after.fingerprint:
                return after
        raise SalesError("SOURCE_CHANGED_DURING_READ", 503)
