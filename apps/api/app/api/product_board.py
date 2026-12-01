"""M1只读协议；GET不触发上游访问或任务。"""

import json
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from app.api.homepage import cached_response, observe_homepage
from app.api.product_board_schemas import (
    CatalogData,
    Envelope,
    ErrorEnvelope,
    MetaData,
    OptionsData,
    OverviewData,
    PageData,
    RisksData,
    ScoreDetail,
    ScoresData,
)
from app.core.overview_cache import DefaultOverviewCache
from app.modules.product_board.query import (
    BoardQuery,
    catalog,
    days,
    dimension_selection,
    filtered_overview,
    listing_directory,
    options,
    overview,
    risk_feed,
    score_cards,
)
from app.modules.product_board.repository import snapshot, wire

router = APIRouter(
    prefix="/api/v1/products",
    tags=["商品经营"],
    responses={s: {"model": ErrorEnvelope} for s in (409, 422, 503)},
)


def response(request, data, repo):
    return wire(
        dict(data=data, meta=dict(data_version=repo.token, request_id=request.state.request_id))
    )


@router.get("/meta", response_model=Envelope[MetaData])
def meta(request: Request, homepage: bool = False):
    with snapshot(request.app.state.engine) as repo:
        observe_homepage(request, "products", repo.token, required=homepage)
        return response(request, repo.meta(), repo)


def query(
    date_from: date,
    date_to: date,
    shop_id: Annotated[list[str] | None, Query()] = None,
    operator: Annotated[list[str] | None, Query()] = None,
    category: Annotated[list[str] | None, Query()] = None,
    level: Annotated[list[str] | None, Query()] = None,
    listing_ids: Annotated[list[str] | None, Query()] = None,
    keyword: str = Query("", max_length=120),
    page: int = Query(1, ge=1, le=100000),
    page_size: int = 25,
    judgement: str = "",
):
    return BoardQuery(
        date_from,
        date_to,
        *(dimension_selection(values or ()) for values in (shop_id, operator, category, level)),
        tuple(listing_ids or ()),
        keyword,
        page,
        page_size,
        judgement,
    )


def default_overview_query(repo):
    return BoardQuery(max(repo.start, repo.end - timedelta(days=30)), repo.end)


def daily_overview_query(repo):
    return BoardQuery(repo.end, repo.end)


@contextmanager
def directory_snapshot(state, version, q, *, new_only=False, score_cards_window=False):
    """默认日期的目录与明细/评分复用相同投影；同版冷读在归还连接后等待。"""
    cache = state.product_directory_cache
    with snapshot(state.engine, version) as repo:
        q.validate(repo)
        start, end = (repo.start, repo.end) if score_cards_window else (q.start, q.end)
        default_start = repo.start if new_only else default_overview_query(repo).start
        if (start, end) != (default_start, repo.end):
            yield repo, None
            return
        key = (version, start, end, new_only)
        payload = cache.get(key)
        if payload is not None:
            yield repo, json.loads(payload)
            return

    def compute():
        with snapshot(state.engine, version) as repo:
            items = listing_directory(repo, start, end, new_only)
        return json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()

    payload = cache.get_or_compute(key, compute)
    with snapshot(state.engine, version) as repo:
        yield repo, json.loads(payload)


def cached_overview(
    engine, cache: DefaultOverviewCache, q: BoardQuery, version: str, *, scoped=False
):
    """后台预热和请求共用一次版本校验后的计算。"""

    def compute():
        with snapshot(engine, version) as repo:
            calculate = (
                filtered_overview
                if any((q.shop, q.operator, q.category, q.level, q.products, q.keyword))
                else overview
            )
            data = OverviewData.model_validate(wire(calculate(repo, q)))
            return data.model_dump_json().encode()

    return cache.get_or_compute((version, q) if scoped else version, compute)


def cached_risks(engine, cache, q, version):
    def compute():
        with snapshot(engine, version) as repo:
            data = RisksData.model_validate(wire(risk_feed(repo, q)))
            return data.model_dump_json().encode()

    return cache.get_or_compute((version, q), compute)


def prewarm_products(engine, state, preparation):
    """一个版本检查服务商品页默认总览、运营中心单日总览与默认31日风险。"""
    with snapshot(engine) as repo:
        version = repo.token
        if not preparation.needs_build(version):
            return version, None
        period, daily = default_overview_query(repo), daily_overview_query(repo)
    period_size = len(cached_overview(engine, state.product_overview_cache, period, version))
    entries = [(state.product_overview_cache, version, period_size)]
    if daily != period:
        daily_size = len(
            cached_overview(engine, state.product_daily_overview_cache, daily, version)
        )
        entries.append((state.product_daily_overview_cache, version, daily_size))
    risk_size = len(cached_risks(engine, state.product_risk_cache, period, version))
    entries.append((state.product_risk_cache, (version, period), risk_size))
    # 长读使用固定快照；最后一项计算期间若已换版，不报告旧版本就绪。
    with snapshot(engine, version):
        preparation.publish(version, entries)
    return version, sum(size for _, _, size in entries)


@router.get("/overview", response_model=Envelope[OverviewData])
def get_overview(
    request: Request,
    q: Annotated[BoardQuery, Depends(query)],
    data_version: str = Query(min_length=1, max_length=100),
):
    engine = request.app.state.engine
    with snapshot(engine, data_version) as repo:
        request.app.state.homepage_preparations["products"].observe(repo.token)
        if q == default_overview_query(repo):
            cache = request.app.state.product_overview_cache
        elif q == daily_overview_query(repo):
            cache = request.app.state.product_daily_overview_cache
        else:
            cache = request.app.state.product_scoped_overview_cache
        scoped = cache is request.app.state.product_scoped_overview_cache
    payload = cached_overview(engine, cache, q, data_version, scoped=scoped)
    return cached_response(request, data_version, payload)


@router.get("/risks", response_model=Envelope[RisksData])
def get_risks(
    request: Request,
    q: Annotated[BoardQuery, Depends(query)],
    data_version: str = Query(min_length=1, max_length=100),
):
    state = request.app.state
    with snapshot(state.engine, data_version) as repo:
        state.homepage_preparations["products"].observe(repo.token)
        if q != default_overview_query(repo):
            return response(request, risk_feed(repo, q), repo)
    payload = cached_risks(state.engine, state.product_risk_cache, q, data_version)
    return cached_response(request, data_version, payload)


@router.get("/options", response_model=Envelope[OptionsData])
def get_options(
    request: Request,
    q: Annotated[BoardQuery, Depends(query)],
    data_version: str = Query(min_length=1, max_length=100),
    scope: Literal["main", "score", "detail"] = "main",
    selected_listing_ids: Annotated[list[str] | None, Query(max_length=20)] = None,
):
    with snapshot(request.app.state.engine, data_version) as repo:
        return response(
            request, options(repo, q, tuple(selected_listing_ids or ()), scope == "score"), repo
        )


@router.get("/catalog", response_model=Envelope[CatalogData])
def get_catalog(
    request: Request,
    date_from: date,
    date_to: date,
    data_version: str = Query(min_length=1, max_length=100),
    scope: Literal["main", "score", "detail"] = "main",
):
    q = BoardQuery(date_from, date_to)
    with directory_snapshot(request.app.state, data_version, q, new_only=scope == "score") as (
        repo,
        directory,
    ):
        return response(request, catalog(repo, q, scope == "score", directory=directory), repo)


@router.get("/scores", response_model=Envelope[ScoresData])
def get_scores(
    request: Request,
    q: Annotated[BoardQuery, Depends(query)],
    data_version: str = Query(min_length=1, max_length=100),
):
    with directory_snapshot(
        request.app.state, data_version, q, new_only=True, score_cards_window=True
    ) as (repo, directory):
        return response(request, score_cards(repo, q, directory=directory), repo)


@router.get("/scores/{listing_id}", response_model=Envelope[ScoreDetail | None])
def get_score_detail(
    request: Request, listing_id: str, data_version: str = Query(min_length=1, max_length=100)
):
    with snapshot(request.app.state.engine, data_version) as repo:
        result = score_cards(repo, BoardQuery(repo.start, repo.end, size=100), listing_id)
        return response(request, result["items"][0] if result["items"] else None, repo)


@router.get("/days", response_model=Envelope[PageData])
def get_days(
    request: Request,
    q: Annotated[BoardQuery, Depends(query)],
    data_version: str = Query(min_length=1, max_length=100),
):
    with directory_snapshot(request.app.state, data_version, q) as (repo, directory):
        return response(request, days(repo, q, directory=directory), repo)
