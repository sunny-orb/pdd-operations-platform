"""M5固定报告GET协议；普通读取不接上游、不登记任务。"""

import json
import logging
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from app.api.aftersales_schemas import Analysis, Envelope, Meta, Options, Overview
from app.api.homepage import observe_homepage
from app.modules.aftersales.analysis import analysis
from app.modules.aftersales.query import AfterQuery, options, overview, prefetch_overview_inputs
from app.modules.aftersales.repository import snapshot
from app.modules.aftersales.targets import add_target_ranges
from app.modules.product_board.repository import BoardError, wire

router = APIRouter(prefix="/api/v1/aftersales", tags=["售后分析"])
# 浏览器单次十秒。等待共用冷输入计入快照核验耗时，留出回包时间。
REPORT_ROW_WAIT_SECONDS = 8


def query(
    report_id: str | None = Query(None, min_length=1, max_length=128),
    category: str = Query("", max_length=200),
    keyword: str = Query("", max_length=120),
    focus: Literal["all", "size", "quality"] = "all",
    view: Literal["category", "style", "mom", "yoy", "quality", "history"] = "category",
    page: int = Query(1, ge=1, le=100000),
    size: int = 25,
):
    if size not in (25, 50, 100):
        raise BoardError("PAGE_SIZE_INVALID", 422)
    return AfterQuery(report_id, category, keyword.strip(), focus, view, page, size)


def decimal_wire(value):
    """API只输出普通十进制字符串；真实零及极小比率不转指数记法。"""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {k: decimal_wire(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [decimal_wire(v) for v in value]
    return wire(value)


def response(repo, data):
    return decimal_wire(dict(data=data, meta=repo.metadata()))


def calculate_overview(repo, scope):
    data = add_target_ranges(repo, scope, overview(repo, scope))
    return Overview.model_validate(decimal_wire(data)).model_dump_json().encode()


def overview_scope(repo, q):
    default_id = repo.defaults[0]["id"] if repo.defaults else None
    return replace(
        q,
        report_id=None if q.report_id == default_id else q.report_id,
        view="category",
        page=1,
        size=25,
    )


def overview_payload(repo, q, cache, *, defer_default=False):
    """同报告和筛选共用经营结果；默认冷读可在验证事务外排队计算。"""
    scope = overview_scope(repo, q)
    key = (repo.token, scope)
    payload = cache.get(key)
    if payload is None:
        if defer_default and repo.report and scope == AfterQuery():
            return None
        payload = calculate_overview(repo, scope)
        cache.put(key, payload)
    return payload


@contextmanager
def report_rows_snapshot(engine, report_id, token, *, rows_cache, row_keys=None):
    """同批冷读最多等一次。等候前释放连接，重开快照仍验证调用者指定的报告和版本。"""
    deadline = monotonic() + REPORT_ROW_WAIT_SECONDS
    with snapshot(engine, report_id, token, rows_cache=rows_cache) as repo:
        keys = repo.report_row_keys() if row_keys is None else row_keys(repo)
        with rows_cache.loading_report(keys) as waiting:
            if waiting is None:
                yield repo
                return
    if not waiting.wait(max(0, deadline - monotonic())):
        raise BoardError("QUERY_TIMEOUT", 504)
    # 输入超预算或者另一视图出错时，这个请求仍按自己的报告/筛选读取并报告实际结果。
    with snapshot(engine, report_id, token, rows_cache=rows_cache) as repo:
        yield repo


def overview_row_keys(repo, scope):
    prefetch_overview_inputs(repo, scope)
    return repo.report_row_keys()


def cached_report(engine, cache, version, scope):
    """等待时不占连接；计算时重新固定报告及其版本，计算结果不含同步状态。"""

    def compute():
        with report_rows_snapshot(
            engine,
            scope.report_id,
            version,
            rows_cache=cache.rows,
            row_keys=lambda repo: overview_row_keys(repo, scope),
        ) as repo:
            return calculate_overview(repo, scope)

    return cache.get_or_compute((version, scope), compute)


class HistoricalReportPrewarm:
    """三域首页就绪后，每轮最多补一个历史选项；各报告独立退避。"""

    def __init__(self, required_groups, interval):
        self.required_groups = required_groups
        self.interval = interval
        self.version = None
        self.pending = []

    def schedule(self, version, report_ids):
        if version != self.version:
            self.version = version
            self.pending = [(report_id, 0, 0.0) for report_id in report_ids]

    def prepare_one(self, engine, cache, version):
        if (
            not self.pending
            or version != self.version
            or not all(g.ready() for g in self.required_groups)
        ):
            return
        now = monotonic()
        item = next((item for item in self.pending if item[2] <= now), None)
        if item is None:
            return
        report_id, failures, _ = item
        self.pending.remove(item)
        try:
            cached_report(engine, cache, version, AfterQuery(report_id=report_id))
        except Exception as exc:
            failures = min(failures + 1, 3)
            self.pending.append((report_id, failures, monotonic() + self.interval * 2**failures))
            reason = exc.code if isinstance(exc, BoardError) else type(exc).__name__
            logging.getLogger("uvicorn.error.overview_prewarm").warning(
                "售后历史选项预热未完成 reason=%s", reason
            )


def prewarm_aftersales_overview(engine, cache, previous_version, *, preparation=None, history=None):
    """准备默认报告；生产的三个历史选项共用原巡检，在后续空闲轮次逐个准备。"""
    default = AfterQuery()
    with snapshot(engine, rows_cache=cache.rows) as repo:
        version = repo.token
        build = preparation is None or preparation.needs_build(version)
        if not repo.report:
            if preparation is not None and build:
                preparation.publish(version, [])
            return version, None
        if version == previous_version and cache.contains((version, default)):
            return version, None
        report_ids = [report["id"] for report in repo.defaults[1:4]]
    if history is not None:
        history.schedule(version, report_ids)
    if not build:
        if history is not None:
            history.prepare_one(engine, cache, version)
        return version, None
    size = len(cached_report(engine, cache, version, default))
    if preparation is not None:
        with snapshot(engine, token=version, rows_cache=cache.rows):
            preparation.publish(version, [(cache, (version, default), size)])
    if history is None:
        for report_id in report_ids:
            cached_report(engine, cache, version, AfterQuery(report_id=report_id))
    return version, size


@router.get("/meta", response_model=Envelope[Meta])
def get_meta(
    request: Request,
    report_id: str | None = Query(None, min_length=1, max_length=128),
    homepage: bool = False,
):
    with snapshot(
        request.app.state.engine,
        report_id,
        rows_cache=request.app.state.aftersales_overview_cache.rows,
    ) as repo:
        default_report = bool(repo.defaults and repo.report["id"] == repo.defaults[0]["id"])
        observe_homepage(request, "aftersales", repo.token, required=homepage and default_report)
        metadata = repo.metadata()
        return dict(data=metadata, meta=metadata)


@router.get("/options", response_model=Envelope[Options])
def get_options(
    request: Request,
    q: Annotated[AfterQuery, Depends(query)],
    data_version: str | None = Query(None, min_length=1, max_length=100),
):
    with snapshot(
        request.app.state.engine,
        q.report_id,
        data_version,
        rows_cache=request.app.state.aftersales_overview_cache.rows,
    ) as repo:
        return response(repo, options(repo, q))


@router.get("/overview", response_model=Envelope[Overview])
def get_overview(
    request: Request,
    q: Annotated[AfterQuery, Depends(query)],
    data_version: str | None = Query(None, min_length=1, max_length=100),
    detail: Literal["full", "summary"] = "full",
):
    state = request.app.state
    cache = state.aftersales_overview_cache

    def report_response(repo, payload):
        data = json.loads(payload)
        if q.report_id:
            # 最新默认模式与点选最新一期共用指标，趋势仍严格按当前模式展示。
            data["trend"] = [point for point in data["trend"] if point["id"] == q.report_id]
        if detail == "summary":
            data["actions"] = []
            data["category_actions"] = data["category_actions"][:3]
            data["style_actions"] = data["style_actions"][:3]
        return dict(data=data, meta=repo.metadata())

    def uncached_row_keys(repo):
        scope = overview_scope(repo, q)
        if scope == AfterQuery() or cache.contains((repo.token, scope)):
            return frozenset()
        return overview_row_keys(repo, scope)

    with report_rows_snapshot(
        state.engine,
        q.report_id,
        data_version,
        rows_cache=cache.rows,
        row_keys=uncached_row_keys,
    ) as repo:
        version = repo.token
        state.homepage_preparations["aftersales"].observe(version)
        payload = overview_payload(repo, q, cache, defer_default=True)
        if payload is not None:
            return report_response(repo, payload)
    try:
        payload = cached_report(state.engine, cache, version, AfterQuery())
        with snapshot(state.engine, q.report_id, version, rows_cache=cache.rows) as repo:
            return report_response(repo, payload)
    except BoardError as exc:
        if data_version is not None or exc.code != "DATA_VERSION_CHANGED":
            raise
    # 未指定版本的原调用要求“当前报告”。先取冷算名额再开新快照，合并换版时的回读。
    with (
        state.homepage_build_slot,
        snapshot(state.engine, q.report_id, rows_cache=cache.rows) as repo,
    ):
        state.homepage_preparations["aftersales"].observe(repo.token)
        return report_response(repo, overview_payload(repo, q, cache))


@router.get("/analysis", response_model=Envelope[Analysis], response_model_exclude_none=False)
def get_analysis(
    request: Request,
    q: Annotated[AfterQuery, Depends(query)],
    data_version: str | None = Query(None, min_length=1, max_length=100),
):
    read = report_rows_snapshot if q.view in ("category", "style", "quality") else snapshot
    with read(
        request.app.state.engine,
        q.report_id,
        data_version,
        rows_cache=request.app.state.aftersales_overview_cache.rows,
    ) as repo:
        return response(repo, analysis(repo, q))
