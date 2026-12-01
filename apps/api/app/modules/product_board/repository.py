"""只读RR快照固定资料及经营版本；完整身份、逐字段共识和过滤集中在SQL。"""

import hashlib
import json
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from app.db.listing_facts import grouped_listing_facts

from . import read_queries
from .comparison import PERIOD_FIELDS, PeriodSummary
from .profile_rules import resolve_profile_fields
from .source import windows

CODES = ("product_daily", "product_promotion", "profile_records", "profile_links")
DEFINITION_REVISION = (
    "m1-board-query-v1:"
    + hashlib.sha256(
        Path(__file__).parents[1].joinpath("sales/source_policy.py").read_bytes()
        + Path(__file__).parents[2].joinpath("db/listing_facts.py").read_bytes()
        + b"".join(
            Path(__file__).with_name(name).read_bytes()
            for name in (
                "query.py",
                "metrics.py",
                "risk_rules.py",
                "repository.py",
                "read_queries.py",
                "profile_rules.py",
                "filter_projection.py",
                "actions.py",
                "health.py",
                "comparison.py",
                "diagnosis.py",
            )
        )
    ).hexdigest()
)


class BoardError(Exception):
    def __init__(self, code, status=422):
        self.code, self.status = code, status


def wire(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: wire(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [wire(v) for v in value]
    return value


def source_sync_status(connection, versions):
    """固定三来源版本查真正接收成功时间；本地资料重建不覆盖上游失败/新鲜度。"""
    attempt = (
        connection.execute(
            sa.text(
                "SELECT status,started_at,finished_at,error_code FROM public.task_runs "
                "WHERE job_code='sync_product_board' ORDER BY queued_at DESC,id DESC LIMIT 1"
            )
        )
        .mappings()
        .first()
    )
    success = connection.execute(
        sa.text(
            "SELECT t.finished_at FROM public.task_runs t "
            "WHERE t.job_code='sync_product_board' AND t.status='succeeded' AND "
            "EXISTS (SELECT 1 FROM public.version_inputs i WHERE "
            "i.output_version_id=t.result_version_id AND i.input_role='product_current' "
            "AND i.input_version_id=:product_daily) AND "
            "EXISTS (SELECT 1 FROM public.version_inputs i WHERE "
            "i.output_version_id=t.result_version_id AND i.input_role='ad_current' "
            "AND i.input_version_id=:product_promotion) AND "
            "EXISTS (SELECT 1 FROM public.version_inputs i WHERE "
            "i.output_version_id=t.result_version_id AND i.input_role='profile_records' "
            "AND i.input_version_id=:profile_records) "
            "ORDER BY t.finished_at DESC LIMIT 1"
        ),
        {code: versions[code]["id"] for code in CODES if code != "profile_links"},
    ).scalar_one_or_none()
    return attempt, success


def query_version(ids):
    """商品页查询版本包含经营、资料及当时已发布的可选评分头。"""
    return hashlib.sha256(
        json.dumps({**ids, "definition": DEFINITION_REVISION}, sort_keys=True).encode()
    ).hexdigest()


@contextmanager
def snapshot(engine, token=None):
    if engine is None:
        raise BoardError("DATABASE_UNAVAILABLE", 503)
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c, c.begin():
            c.execute(sa.text("SET TRANSACTION READ ONLY"))
            versions = {
                r["dataset_code"]: dict(r)
                for r in c.execute(
                    sa.text(
                        "SELECT v.* FROM public.current_datasets d JOIN "
                        "public.dataset_versions v ON d.version_id=v.id "
                        "WHERE v.state='published' AND d.dataset_code=ANY(:codes)"
                    ),
                    dict(codes=[*CODES, "score_standards", "product_scores"]),
                ).mappings()
            }
            if any(code not in versions for code in CODES):
                raise BoardError("PRODUCTS_NOT_CONNECTED", 503)
            ids = {code: r["id"] for code, r in versions.items()}
            vector = query_version(ids)
            if token is not None and vector != token:
                raise BoardError("DATA_VERSION_CHANGED", 409)
            inputs = dict(
                c.execute(
                    sa.text(
                        "SELECT input_role,input_version_id FROM "
                        "public.version_inputs WHERE output_version_id=:v "
                    ),
                    dict(v=ids["profile_links"]),
                ).all()
            )
            if any(
                inputs.get(role) != ids[code]
                for role, code in (
                    ("profile_records", "profile_records"),
                    ("product_current", "product_daily"),
                    ("ad_current", "product_promotion"),
                )
            ):
                raise BoardError("INCOMPATIBLE_INPUTS", 503)
            yield Repository(c, versions, vector)
    except SQLAlchemyError as exc:
        raise BoardError("DATABASE_UNAVAILABLE", 503) from exc


class Repository:
    def __init__(self, connection, versions, token):
        self.c, self.versions, self.token = connection, versions, token
        self.start = max(
            versions["product_daily"]["period_start"],
            versions["product_daily"]["period_end"] - timedelta(days=59),
        )
        self.params = {code: r["id"] for code, r in versions.items()}
        self.latest_data_date = connection.execute(
            sa.text(
                "SELECT max(business_date) FROM public.read_product_daily_facts "
                "WHERE dataset_version_id=:product_daily"
            ),
            self.params,
        ).scalar_one()
        # 去年同期和前期扩展窗也在同一版本。只有本期有行时才以观察日收窄可选窗口。
        self.end = (
            self.latest_data_date
            if self.latest_data_date is not None and self.latest_data_date >= self.start
            else versions["product_daily"]["period_end"]
        )

    def meta(self):
        attempt, success = source_sync_status(self.c, self.versions)
        current_window, year_window = windows(self.versions["product_daily"]["period_end"])
        counts = self.c.execute(
            sa.text(
                "SELECT count(*),count(DISTINCT "
                "listing_id),min(business_date),max(business_date) FROM "
                "public.read_product_daily_facts WHERE "
                "dataset_version_id=:product_daily AND "
                "(business_date BETWEEN :start AND :end OR "
                "business_date BETWEEN :year_start AND :year_end) "
            ),
            dict(
                self.params,
                start=current_window[0],
                end=current_window[1],
                year_start=year_window[0],
                year_end=year_window[1],
            ),
        ).one()
        coverage = {code: [] for code in CODES}
        observed_through = {
            "product_daily": self.latest_data_date,
            "product_promotion": self.c.execute(
                sa.text(
                    "SELECT max(period_start) FROM public.read_product_promotion_records "
                    "WHERE dataset_version_id=:product_promotion"
                ),
                self.params,
            ).scalar_one(),
        }
        for row in self.c.execute(
            sa.text(
                "SELECT dataset_version_id,window_start,window_end,availability_state,"
                "completeness_state FROM public.coverage_records "
                "WHERE dataset_version_id=ANY(:ids)"
            ),
            dict(ids=[self.params[code] for code in CODES]),
        ).mappings():
            code = next(k for k in CODES if self.params[k] == row["dataset_version_id"])
            coverage[code].append(dict(row))

        def source_status(code):
            states = {r["availability_state"] for r in coverage[code]}
            return (
                "not_received"
                if not states
                else "observed"
                if states == {"observed"}
                else "partial"
                if "observed" in states
                else "no_records"
            )

        return dict(
            data_version=self.token,
            metric_definition_revision=DEFINITION_REVISION,
            date_from=self.start,
            date_to=self.end,
            observed_rows=str(counts[0]),
            product_count=str(counts[1]),
            success_at=success.isoformat() if success else None,
            complete_through=None,
            completeness="unknown",
            profile_basis="按当前资料归属，上架日期适用性未知",
            latest_attempt={
                k: v.isoformat() if hasattr(v, "isoformat") else v
                for k, v in dict(attempt or {}).items()
            },
            sources=[
                dict(
                    dataset=code,
                    table=self.versions[code]["source_locator"],
                    version=self.params[code],
                    observed_through=observed_through.get(code),
                    received_at=self.versions[code]["received_at"].isoformat()
                    if self.versions[code]["received_at"]
                    else None,
                    status=source_status(code),
                    coverage=coverage[code],
                    completeness="unknown",
                )
                for code in CODES
                if code != "profile_links"
            ],
        )

    @cached_property
    def _profiles(self):
        """关系先收敛为一行/链接，保留共识状态及冲突候选，任何资料重复均不放大事实。"""
        rows = self.c.execute(
            sa.text("""SELECT l.listing_id,
          array_agg(DISTINCT nullif(btrim(p.source_product_name_raw),'')) FILTER (WHERE
          nullif(btrim(p.source_product_name_raw),'') IS NOT NULL) names,
          array_agg(DISTINCT nullif(btrim(p.source_category_raw),'')) FILTER (WHERE
          nullif(btrim(p.source_category_raw),'') IS NOT NULL) categories,
          array_agg(DISTINCT nullif(btrim(p.source_level_raw),'')) FILTER (WHERE
          nullif(btrim(p.source_level_raw),'') IS NOT NULL) levels,
          array_agg(DISTINCT nullif(btrim(p.source_operator_raw),'')) FILTER (WHERE
          nullif(btrim(p.source_operator_raw),'') IS NOT NULL) operators,
          array_agg(DISTINCT p.source_style_codes_raw) styles
          FROM public.profile_listing_links l JOIN public.profile_source_records p ON
          p.id=l.profile_record_id
          WHERE l.dataset_version_id=:profile_links AND p.dataset_version_id=:profile_records
          AND l.relationship_status='matched'
          GROUP BY l.listing_id"""),
            self.params,
        ).mappings()
        result = {}
        for r in rows:
            item = resolve_profile_fields(
                {
                    name: r[plural] or []
                    for plural, name in (
                        ("names", "product_name"),
                        ("categories", "category"),
                        ("levels", "level"),
                        ("operators", "operator"),
                    )
                }
            )
            # 候选已去重并排序。同长取排序在前的原名，事实和筛选仍使用完整链接身份。
            operation_names = item["candidates"]["product_name"]
            if len(operation_names) > 1:
                item["product_name"] = max(operation_names, key=len)
                item["field_status"]["product_name"] = "multiple"
                item["resolution_method"]["product_name"] = "longest_operation_name"
            item.update(listed_date=None, listed_date_status="unknown")
            item["styles"] = r["styles"] or []
            result[r["listing_id"]] = item
        return result

    def profiles(self):
        return self._profiles

    def identity_rows(self, start, end):
        return read_queries.identity_rows(self.c, self.params["product_daily"], start, end)

    def dimension_identity_values(self, start, end):
        """各比较窗的店铺商品身份，只扫描必要列。"""
        return self.c.execute(
            sa.text(
                "SELECT DISTINCT listing_id,source_shop_id "
                "FROM public.read_product_daily_facts WHERE dataset_version_id=:v "
                "AND business_date BETWEEN :start AND :end"
            ),
            dict(v=self.params["product_daily"], start=start, end=end),
        ).all()

    def keyword_identity_values(self, start, end):
        """返回所有历史名称候选，按具体窗口取名和匹配仍由领域查询决定。"""
        return self.c.execute(
            sa.text(
                "SELECT DISTINCT listing_id,source_product_id,source_product_name "
                "FROM public.read_product_daily_facts WHERE dataset_version_id=:v "
                "AND business_date BETWEEN :start AND :end"
            ),
            dict(v=self.params["product_daily"], start=start, end=end),
        ).all()

    def period_revenue_by_listing(self, start, end):
        """用精确金额求风险排名池的链接总额，保留零值与负值。"""
        return dict(
            self.c.execute(
                sa.text(
                    "SELECT listing_id,sum(product_revenue) FROM public.read_product_daily_facts "
                    "WHERE dataset_version_id=:v AND business_date BETWEEN :start AND :end "
                    "AND product_revenue IS NOT NULL GROUP BY listing_id"
                ),
                dict(v=self.params["product_daily"], start=start, end=end),
            ).all()
        )

    def page_rows(self, start, end, listing_ids, page, size):
        return read_queries.page_rows(
            self.c, self.params["product_daily"], start, end, listing_ids, page, size
        )

    def rows_at(self, keys):
        return read_queries.rows_at(self.c, self.params["product_daily"], keys)

    def listing_identities(self, listing_ids):
        """为评分补齐无经营事实的已关联资料链接；仅查本地身份，不读取上游。"""
        if not listing_ids:
            return []
        return [
            dict(row)
            for row in self.c.execute(
                sa.text(
                    "SELECT l.id listing_id,l.shop_id,l.platform_product_id product_id,"
                    "s.shop_name FROM public.listings l JOIN public.shops s ON s.id=l.shop_id "
                    "WHERE l.id=ANY(:ids) ORDER BY l.shop_id,l.platform_product_id"
                ),
                dict(ids=list(listing_ids)),
            ).mappings()
        ]

    _DAILY_COLS = (
        "id,listing_id,business_date,source_shop_id,source_shop_name,"
        "source_product_id,source_product_name,"
        "views,visitors,favorites,buyers,orders,units,product_revenue"
    )
    _ADS_COLS = (
        "id,source_row_key,listing_id,period_start,source_shop_id,source_shop_name,"
        "source_product_id,source_product_name,"
        "spend,transaction_spend,attributed_revenue,attributed_deals,"
        "net_attributed_revenue,net_attributed_deals,"
        "settled_attributed_revenue,settled_attributed_deals,"
        "impressions,clicks,"
        "source_grouping,promotion_name,promotion_type,bidding_method,source_deleted_label"
    )

    def period_summaries(self, start, end):
        """同快照/版本的严格日合计；返回少量摘要，不读取或持久化历史事实副本。"""
        fields = []
        for field in PERIOD_FIELDS:
            finite = (
                f" AND {field} NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)"
                if field == "product_revenue"
                else ""
            )
            fields.append(
                f"CASE WHEN count({field})=count(*) AND bool_and({field}>=0{finite}) "
                f"THEN sum({field}) END AS {field}"
            )
        rows = self.c.execute(
            sa.text(
                "SELECT business_date,count(*) AS row_count,"
                + ",".join(fields)
                + " FROM public.read_product_daily_facts WHERE dataset_version_id=:v "
                "AND business_date BETWEEN :start AND :end GROUP BY business_date"
            ),
            dict(v=self.params["product_daily"], start=start, end=end),
        ).mappings()
        return {
            row["business_date"]: PeriodSummary(
                row["row_count"],
                {
                    field: None if row[field] is None else Decimal(row[field])
                    for field in PERIOD_FIELDS
                },
            )
            for row in rows
        }

    def overview_rows(self, start, end, *, listing_ids=None):
        """总览按身份分批传输原值；各经营窗先约束候选，再按原顺序还原每条事实。"""
        where = "dataset_version_id=:version AND business_date BETWEEN :start AND :end"
        params = dict(version=self.params["product_daily"], start=start, end=end)
        if listing_ids is not None:
            candidates = tuple(listing_ids)
            if not candidates:
                return []
            where += " AND " + read_queries.LISTING_FILTER
            params.update(read_queries.listing_filter(candidates))
        return grouped_listing_facts(
            self.c,
            table="read_product_daily_facts",
            day="business_date",
            day_key="business_date",
            measures=(
                "views",
                "visitors",
                "favorites",
                "buyers",
                "orders",
                "units",
                "product_revenue",
            ),
            order="business_date,source_shop_id,source_product_id,source_row_key",
            where=where,
            params=params,
        )

    def rows(
        self, start, end, *, ads=False, listing_ids=None, risk_only=False, include_identity=True
    ):
        """固定版本/日期读取必要度量；风险投影保留身份和三项规则输入。"""
        if listing_ids is not None and not listing_ids:
            return []
        table = "read_product_promotion_records" if ads else "read_product_daily_facts"
        code = "product_promotion" if ads else "product_daily"
        day = "period_start" if ads else "business_date"
        where = f"dataset_version_id=:v AND {day} BETWEEN :start AND :end"
        params = dict(v=self.params[code], start=start, end=end)
        if listing_ids is not None:
            where += " AND " + read_queries.LISTING_FILTER
            params.update(read_queries.listing_filter(listing_ids))
        order = f"{day},source_shop_id,source_product_id,source_row_key"
        if risk_only and not ads:
            return grouped_listing_facts(
                self.c,
                table=table,
                day=day,
                day_key=day,
                measures=("visitors", "orders", "product_revenue"),
                order=order,
                where=where,
                params=params,
            )
        cols = self._ADS_COLS if ads else self._DAILY_COLS
        if not include_identity and not ads:
            cols = cols.removeprefix("id,")
        result = self.c.execute(
            sa.text(f"SELECT {cols} FROM public.{table} WHERE {where} ORDER BY {order}"),
            params,
        )
        # 列名只读取一次；避开每行Mapping包装，仍保留原值类型与稳定行序。
        keys = tuple(result.keys())
        return [dict(zip(keys, row, strict=True)) for row in result]
