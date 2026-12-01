"""M2独立RR快照；商品固定相容四头，店铺仅绑定两渠道。"""

import hashlib
import json
from contextlib import contextmanager
from datetime import timedelta
from functools import cached_property
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.exc import SQLAlchemyError

from app.db.listing_facts import grouped_listing_facts
from app.modules.product_board.repository import BoardError, source_sync_status
from app.modules.product_board.repository import Repository as ProductRepository
from app.modules.sales.datasets import HISTORY_SPEC
from app.modules.sales.promotion_history import effective_rows, history_rows, supplement_audit

from . import metrics as promotion_metrics

PRODUCT_CODES = ("product_daily", "product_promotion", "profile_records", "profile_links")
STORE_CODES = ("shop_channel_product_promotion", "shop_channel_star_shop")


def definition_revision():
    """绑定本域及实际使用的共享查询规则，避免来源未变时复用旧目录版本。"""
    shared = Path(__file__).parents[1]
    return (
        "m2-v1:"
        + hashlib.sha256(
            promotion_metrics.definition_revision().encode()
            + shared.parent.joinpath("db/listing_facts.py").read_bytes()
            + b"".join(
                shared.joinpath(name).read_bytes()
                for name in (
                    "sales/promotion_history.py",
                    "sales/source_policy.py",
                    "product_board/profile_rules.py",
                    "product_board/filter_projection.py",
                    "product_board/metrics.py",
                    "product_board/repository.py",
                )
            )
            + b"".join(
                Path(__file__).with_name(name).read_bytes()
                for name in ("repository.py", "query.py", "diagnosis.py")
            )
        ).hexdigest()
    )


def query_version(mode, ids):
    """按域、查询口径和实际输入生成页面及问答共用的版本标识。"""
    return hashlib.sha256(
        json.dumps(
            {"mode": mode, "definition": definition_revision(), **ids}, sort_keys=True
        ).encode()
    ).hexdigest()


@contextmanager
def snapshot(engine, mode, token=None):
    """同快照读版本、事实与资料；token过期409，缺失来源503，无写入。"""
    if engine is None:
        raise BoardError("DATABASE_UNAVAILABLE", 503)
    codes = PRODUCT_CODES if mode == "product" else (*STORE_CODES, HISTORY_SPEC.code)
    try:
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c, c.begin():
            c.execute(sa.text("SET TRANSACTION READ ONLY"))
            versions = {
                r["dataset_code"]: dict(r)
                for r in c.execute(
                    sa.text(
                        "SELECT v.* FROM public.current_datasets d JOIN public.dataset_versions v "
                        "ON v.id=d.version_id WHERE v.state='published' "
                        "AND d.dataset_code=ANY(:codes)"
                    ),
                    dict(codes=list(codes)),
                ).mappings()
            }
            if not versions or (mode == "product" and any(x not in versions for x in codes)):
                raise BoardError("PROMOTION_NOT_CONNECTED", 503)
            vector = query_version(mode, {code: row["id"] for code, row in versions.items()})
            if token is not None and token != vector:
                raise BoardError("DATA_VERSION_CHANGED", 409)
            if mode == "product":
                inputs = dict(
                    c.execute(
                        sa.text(
                            "SELECT input_role,input_version_id FROM public.version_inputs "
                            "WHERE output_version_id=:v"
                        ),
                        dict(v=versions["profile_links"]["id"]),
                    ).all()
                )
                if any(
                    inputs.get(role) != versions[code]["id"]
                    for role, code in (
                        ("profile_records", "profile_records"),
                        ("product_current", "product_daily"),
                        ("ad_current", "product_promotion"),
                    )
                ):
                    raise BoardError("INCOMPATIBLE_INPUTS", 503)
            repo = Repository(c, mode, versions, vector)
            yield repo
    except SQLAlchemyError as exc:
        raise BoardError("DATABASE_UNAVAILABLE", 503) from exc


class Repository:
    def __init__(self, connection, mode, versions, token):
        self.c, self.mode, self.versions, self.token = connection, mode, versions, token
        # 仅属于本次RR只读事务；资料/覆盖上下文不跨请求或发布版本复用。
        self.label_cache = {}
        self.coverage_member_cache = {}

    def rows_for_windows(self, windows, listing_ids=None, *, metrics_only=False):
        """固定日期和身份读取原行；商品汇总/诊断可只取其使用的身份、日期及度量。"""
        if self.mode == "store":
            return self.store_rows_for_windows(windows)
        if windows == [] or listing_ids is not None and not listing_ids:
            return []
        where = ["dataset_version_id=:v", "period_start IS NOT NULL"]
        params = dict(v=self.versions["product_promotion"]["id"])
        if windows is not None:
            clauses = []
            for index, (start, end) in enumerate(windows):
                clauses.append(f"period_start BETWEEN :start{index} AND :end{index}")
                params.update({f"start{index}": start, f"end{index}": end})
            where.append("(" + " OR ".join(clauses) + ")")
        if listing_ids is not None:
            where.append("listing_id=ANY(:listing_ids)")
            params["listing_ids"] = list(listing_ids)
        condition = " AND ".join(where)
        if metrics_only:
            return grouped_listing_facts(
                self.c,
                table="read_product_promotion_records",
                day="period_start",
                day_key="date",
                measures=tuple(promotion_metrics.FIELDS.values()),
                order="source_row_key,id",
                where=condition,
                params=params,
            )
        return [
            dict(row)
            for row in self.c.execute(
                sa.text(
                    "SELECT id,dataset_version_id,source_row_key,period_start,period_start AS date,"
                    "listing_id,source_shop_id,source_shop_name,source_product_id,"
                    "source_product_name,spend,attributed_revenue,net_attributed_revenue,"
                    "attributed_deals,impressions,clicks "
                    "FROM public.read_product_promotion_records "
                    f"WHERE {condition} ORDER BY source_row_key,id"
                ),
                params,
            ).mappings()
        ]

    @cached_property
    def rows(self):
        """仅经营查询加载事实；元信息、商品目录不经过整批事实反序列化。"""
        return self.rows_for_windows(None)

    @cached_property
    def warehouse_ids(self):
        return [v["id"] for k, v in self.versions.items() if k in STORE_CODES]

    def store_rows_for_windows(self, windows, shop="", channel=""):
        """只传参与本期/比较的渠道日；同键仍整行采用数仓，保留来源顺序。"""
        if windows == []:
            return []
        fields = (
            "id,dataset_version_id,source_row_key,shop_id,channel_code,"
            "source_shop_id,source_shop_name,source_channel_label,"
            "business_date,spend,attributed_revenue,net_attributed_revenue,"
            "attributed_deals,impressions,clicks"
        )
        where = "dataset_version_id=ANY(:ids) AND business_date IS NOT NULL"
        params = dict(ids=self.warehouse_ids)
        history = self.history
        if windows is not None:
            clauses = []
            for index, (start, end) in enumerate(windows):
                clauses.append(f"business_date BETWEEN :start{index} AND :end{index}")
                params.update({f"start{index}": start, f"end{index}": end})
            where += " AND (" + " OR ".join(clauses) + ")"
            history = [
                row
                for row in history
                if any(start <= row["business_date"] <= end for start, end in windows)
            ]
        if shop:
            where += " AND source_shop_id=:shop"
            params["shop"] = shop
            history = [row for row in history if row["source_shop_id"] == shop]
        if channel:
            where += " AND channel_code=:channel"
            params["channel"] = channel
            history = [row for row in history if row["channel_code"] == channel]
        warehouse = self.c.execute(
            sa.text(
                f"SELECT {fields} FROM public.shop_channel_promotion_daily "
                f"WHERE {where} ORDER BY source_row_key,id"
            ),
            params,
        ).mappings()
        return [
            dict(row, date=row["business_date"]) for row in effective_rows(list(warehouse), history)
        ]

    @cached_property
    def occupied_history_keys(self):
        """仅核对已授权历史行的完整业务键；数仓空指标也覆盖历史行。"""
        keys = [(r["shop_id"], r["business_date"], r["channel_code"]) for r in self.history]
        if not keys or not self.warehouse_ids:
            return []
        stmt = sa.text(
            "SELECT DISTINCT shop_id,business_date,channel_code "
            "FROM public.shop_channel_promotion_daily WHERE dataset_version_id=ANY(:ids) "
            "AND (shop_id,business_date,channel_code) IN :keys"
        ).bindparams(sa.bindparam("keys", expanding=True))
        return self.c.execute(stmt, dict(ids=self.warehouse_ids, keys=keys)).mappings().all()

    @cached_property
    def supplements(self):
        return supplement_audit(self.occupied_history_keys, self.history)

    @cached_property
    def store_coverage(self):
        """每个已发布渠道仅回传起止日及原行总数，再计入生效历史。"""
        result = {
            version: (first, last, count)
            for version, first, last, count in self.c.execute(
                sa.text(
                    "SELECT dataset_version_id,min(business_date),max(business_date),count(*) "
                    "FROM public.shop_channel_promotion_daily WHERE dataset_version_id=ANY(:ids) "
                    "AND business_date IS NOT NULL GROUP BY dataset_version_id"
                ),
                dict(ids=self.warehouse_ids),
            )
        }
        dates = [
            row["business_date"]
            for row, audit in zip(self.history, self.supplements, strict=True)
            if audit["status"] == "supplement"
        ]
        if dates:
            result[self.versions[HISTORY_SPEC.code]["id"]] = min(dates), max(dates), len(dates)
        return result

    @cached_property
    def history(self):
        return history_rows(self.c, self.versions) if self.mode == "store" else []

    @cached_property
    def product_date_counts(self):
        """每个实际观察日的记录数；商品的推荐区间按观察日取足30个。"""
        return dict(
            self.c.execute(
                sa.text(
                    "SELECT period_start,count(*) FROM public.read_product_promotion_records "
                    "WHERE dataset_version_id=:v AND period_start IS NOT NULL "
                    "GROUP BY period_start"
                ),
                dict(v=self.versions["product_promotion"]["id"]),
            ).all()
        )

    @property
    def record_count(self):
        if self.mode == "product":
            return sum(self.product_date_counts.values())
        return sum(count for _, _, count in self.store_coverage.values())

    @cached_property
    def start(self):
        if self.mode == "product":
            return self.versions["product_promotion"]["period_start"]
        return min((first for first, _, _ in self.store_coverage.values()), default=None)

    @cached_property
    def end(self):
        """当前可选范围的最近观察日；独立保留同一版本中的去年同期记录。"""
        if self.mode == "store":
            return max((last for _, last, _ in self.store_coverage.values()), default=None)
        latest = max(self.product_date_counts, default=None)
        return (
            latest
            if self.start is not None and latest is not None and latest >= self.start
            else None
        )

    @cached_property
    def profiles(self):
        return (
            ProductRepository(self.c, self.versions, self.token).profiles()
            if self.mode == "product"
            else {}
        )

    @cached_property
    def listing_ids(self):
        """已发布推广中实际存在的身份，包含比较期，校验时无需读取经营金额。"""
        return set(
            self.c.execute(
                sa.text(
                    "SELECT DISTINCT listing_id FROM public.read_product_promotion_records "
                    "WHERE dataset_version_id=:v AND period_start IS NOT NULL"
                ),
                dict(v=self.versions["product_promotion"]["id"]),
            ).scalars()
        )

    def listing_ids_in_window(self, start, end, *, shop=""):
        """固定发布版取窗口内实有的店铺商品身份；店铺取事实行上的来源身份。"""
        query = (
            "SELECT DISTINCT listing_id FROM public.read_product_promotion_records "
            "WHERE dataset_version_id=:v AND period_start BETWEEN :start AND :end "
            "AND listing_id IS NOT NULL AND listing_id<>''"
        )
        params = dict(v=self.versions["product_promotion"]["id"], start=start, end=end)
        if shop:
            query += " AND source_shop_id=:shop"
            params["shop"] = shop
        return sorted(self.c.execute(sa.text(query), params).scalars())

    def identity_rows(self, start=None, end=None, *, ordered=False, listing_ids=None):
        """仅投影身份与来源名称；已选ID可跨已发布日期回显，不改变日期目录范围。"""
        if listing_ids is not None and not listing_ids:
            return []
        identity = (
            "listing_id,source_shop_id,source_shop_name,source_product_id,source_product_name"
        )
        order = " ORDER BY min(ARRAY[source_row_key,id])" if ordered else ""
        where = ["dataset_version_id=:v", "period_start IS NOT NULL"]
        params = dict(v=self.versions["product_promotion"]["id"])
        if start is not None and end is not None:
            where.append("period_start BETWEEN :start AND :end")
            params.update(start=start, end=end)
        if listing_ids is not None:
            where.append("listing_id=ANY(:listing_ids)")
            params["listing_ids"] = list(listing_ids)
        return [
            dict(r)
            for r in self.c.execute(
                sa.text(
                    f"SELECT max(period_start) AS date,{identity} "
                    "FROM public.read_product_promotion_records WHERE "
                    + " AND ".join(where)
                    + f" GROUP BY {identity}"
                    + order
                ),
                params,
            ).mappings()
        ]

    def daily_product_totals(self, start, end, listing_ids=None):
        """每日独立累计六个已知分子分母；全空保留NULL，成交笔数不取整。"""
        if listing_ids is not None and not listing_ids:
            return []
        where = "dataset_version_id=:v AND period_start BETWEEN :start AND :end"
        params = dict(v=self.versions["product_promotion"]["id"], start=start, end=end)
        if listing_ids is None:
            where += " AND listing_id IS NOT NULL AND listing_id<>''"
        else:
            where += " AND listing_id=ANY(:listing_ids)"
            params["listing_ids"] = list(listing_ids)
        aggregates = ",".join(
            f"sum({field}) AS {field}" for field in promotion_metrics.FIELDS.values()
        )
        return (
            self.c.execute(
                sa.text(
                    f"SELECT period_start AS date,{aggregates} "
                    "FROM public.read_product_promotion_records "
                    f"WHERE {where} GROUP BY period_start ORDER BY period_start DESC"
                ),
                params,
            )
            .mappings()
            .all()
        )

    @cached_property
    def recommended_from(self):
        """元信息与默认展示共用推荐起日；商品模式按实际观察日计数。"""
        if self.mode == "store":
            return max(self.start, self.end - timedelta(days=29)) if self.end else None
        dates = sorted(day for day in self.product_date_counts if self.start and day >= self.start)
        return dates[max(0, len(dates) - 30)] if dates else None

    def store_sync_status(self, codes):
        """每个渠道分别取最新尝试和固定版本成功时间，同一快照只往返一次。"""
        rows = self.c.execute(
            sa.text("""
                SELECT s.code, attempt.status, attempt.started_at, attempt.finished_at,
                       attempt.error_code, success.finished_at AS last_success
                FROM unnest(CAST(:codes AS text[]), CAST(:versions AS text[])) AS s(code, version)
                LEFT JOIN LATERAL (
                    SELECT status,started_at,finished_at,error_code FROM public.task_runs
                    WHERE job_code = 'sync_' || s.code ORDER BY queued_at DESC,id DESC LIMIT 1
                ) attempt ON true
                LEFT JOIN LATERAL (
                    SELECT finished_at FROM public.task_runs
                    WHERE status='succeeded' AND result_version_id=s.version
                    ORDER BY finished_at DESC LIMIT 1
                ) success ON true
            """),
            dict(
                codes=list(codes),
                versions=[self.versions.get(code, {}).get("id") for code in codes],
            ),
        ).mappings()
        fields = ("status", "started_at", "finished_at", "error_code")
        return {
            r["code"]: ({key: r[key] for key in fields} if r["status"] else {}, r["last_success"])
            for r in rows
        }

    def metadata(self):
        """实际观察范围与推荐窗口分开；没有上游完成标记时完整日始终未知。"""
        sources = []
        codes = PRODUCT_CODES if self.mode == "product" else (*STORE_CODES, HISTORY_SPEC.code)
        sync = (
            dict.fromkeys(codes, source_sync_status(self.c, self.versions))
            if self.mode == "product"
            else self.store_sync_status(codes)
        )
        for code in codes:
            version = self.versions.get(code)
            attempt, success = sync[code]
            if self.mode == "product":
                first = (
                    min(self.product_date_counts, default=None)
                    if code == "product_promotion"
                    else None
                )
                last = (
                    max(self.product_date_counts, default=None)
                    if code == "product_promotion"
                    else None
                )
            else:
                first, last, _ = self.store_coverage.get(
                    version["id"] if version else None, (None, None, 0)
                )
            if code == "product_daily" and version:
                first, last = self.c.execute(
                    sa.text(
                        "SELECT min(business_date),max(business_date) "
                        "FROM read_product_daily_facts "
                        "WHERE dataset_version_id=:v"
                    ),
                    dict(v=version["id"]),
                ).one()
            sources.append(
                dict(
                    dataset=code,
                    version=version["id"] if version else None,
                    table=version["source_locator"] if version else None,
                    observed_from=first,
                    observed_through=last,
                    date_status="not_applicable"
                    if code in ("profile_records", "profile_links")
                    else "business_date",
                    business_date_basis="payment_date"
                    if code in (*STORE_CODES, HISTORY_SPEC.code, "product_promotion")
                    else None,
                    attribution_state="source_reported_payment_date"
                    if code in (*STORE_CODES, HISTORY_SPEC.code, "product_promotion")
                    else None,
                    last_success_at=success.isoformat() if success else None,
                    latest_attempt={
                        k: v.isoformat() if hasattr(v, "isoformat") else v
                        for k, v in dict(attempt or {}).items()
                    },
                    status="observed" if version else "not_connected",
                    complete_through=None,
                )
            )
        return dict(
            historical_supplements=self.supplements if self.mode == "store" else [],
            mode=self.mode,
            business_date_basis="payment_date",
            attribution_state="source_reported_payment_date",
            attribution_window_days=None,
            data_version=self.token,
            definition_revision=definition_revision(),
            date_from=self.start,
            date_to=self.end,
            recommended_from=self.recommended_from,
            recommended_to=self.end,
            observed_rows=str(self.record_count),
            complete_through=None,
            completeness="unknown",
            sources=sources,
            profile_basis="当前唯一逐字段资料共识" if self.mode == "product" else None,
        )
