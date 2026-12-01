"""API 应用工厂与统一错误处理。"""

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from threading import Lock
from time import perf_counter
from uuid import uuid4

import psycopg
from anyio import CapacityLimiter, create_task_group, to_thread
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.api.aftersales import HistoricalReportPrewarm, prewarm_aftersales_overview
from app.api.aftersales import router as aftersales_router
from app.api.assistant import router as assistant_router
from app.api.auth import router as auth_router
from app.api.data_status import router as data_status_router
from app.api.product_board import prewarm_products
from app.api.product_board import router as products_router
from app.api.promotion import PAGE_READ_WAIT_SECONDS, prewarm_promotion
from app.api.promotion import router as promotion_router
from app.api.published_versions import router as published_versions_router
from app.api.sales import router as sales_router
from app.api.system import router
from app.api.weather import router as weather_router
from app.core.auth import authorize_request, protect_auth_access_logs
from app.core.config import Settings
from app.core.database_diagnostics import (
    classify_database_failure,
    install_sql_timing,
    request_database_metrics,
)
from app.core.overview_cache import DefaultOverviewCache, HomepagePreparation, PreparationError
from app.db.connection import build_engine
from app.modules.aftersales.read_cache import AftersalesCache
from app.modules.authentication.service import AuthError
from app.modules.product_board.repository import BoardError
from app.modules.sales.contracts import SalesError

logger = logging.getLogger(__name__)
prewarm_logger = logging.getLogger("uvicorn.error.overview_prewarm")
OVERVIEW_PREWARM_INTERVAL = 30


async def run_overview_prewarm(prepare, preparation, label, limiter, wake):
    """每域一次版本检查，共用一个后台名额；失败保留旧结果并有限退避。"""
    failures = 0
    while True:
        started = perf_counter()
        try:
            version, size = await to_thread.run_sync(prepare, limiter=limiter)
            failures = 0
            if size is not None:
                prewarm_logger.info(
                    "%s预热 version=%s cached=%s bytes=%d elapsed_ms=%.2f",
                    label,
                    version,
                    preparation.ready(),
                    size,
                    (perf_counter() - started) * 1000,
                )
        except Exception as exc:
            failures = min(failures + 1, 4)
            reason = (
                exc.code if isinstance(exc, (BoardError, PreparationError)) else type(exc).__name__
            )
            database_failure = classify_database_failure(exc)
            if database_failure:
                failure_code = database_failure.code
            elif isinstance(exc, BoardError) and exc.status >= 500:
                failure_code = exc.code
            elif isinstance(exc, PreparationError) or reason == "DATA_VERSION_CHANGED":
                failure_code = None
            else:
                failure_code = "HOMEPAGE_PREPARATION_FAILED"
            preparation.failed(failure_code)
            prewarm_logger.warning("%s预热未完成 reason=%s", label, reason)
        delay = OVERVIEW_PREWARM_INTERVAL * 2 ** max(0, failures - 1)
        try:
            await asyncio.wait_for(wake.wait(), timeout=delay)
            failures = 0
        except TimeoutError:
            pass
        wake.clear()


def create_app(settings: Settings | None = None) -> FastAPI:
    """构造服务；输入可选配置，返回独立应用，生命周期负责释放连接池。"""
    configured = settings if settings is not None else Settings()
    install_sql_timing()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.assistant_resources = AsyncExitStack()
        # 停止生成后，旧的同步 SQL 仍可收尾；后一条查询在同一线程排队。
        application.state.assistant_query_executor = (
            application.state.assistant_resources.enter_context(
                ThreadPoolExecutor(max_workers=1, thread_name_prefix="assistant-query")
            )
        )
        # 飞书检查与首次规则核验可能需要等待网络，独立于经营 SQL 的执行线程。
        application.state.assistant_sop_executor = (
            application.state.assistant_resources.enter_context(
                ThreadPoolExecutor(max_workers=2, thread_name_prefix="assistant-sop")
            )
        )
        application.state.assistant_agent = None
        application.state.assistant_active = {}
        application.state.engine = build_engine(configured)
        logger.info("API 启动；数据库配置=%s", application.state.engine is not None)
        try:
            if (
                application.state.homepage_preparation_enabled
                and application.state.engine is not None
            ):
                async with create_task_group() as tasks:
                    limiter = CapacityLimiter(1)
                    state = application.state
                    loop = asyncio.get_running_loop()

                    def start_prewarm(key, label, prepare, *args):
                        group = state.homepage_preparations[key]
                        wake = asyncio.Event()
                        group.on_version_change(partial(loop.call_soon_threadsafe, wake.set))
                        job = partial(prepare, state.engine, *args, preparation=group)
                        tasks.start_soon(run_overview_prewarm, job, group, label, limiter, wake)

                    start_prewarm("products", "商品总览与风险", prewarm_products, state)
                    start_prewarm("promotion", "商品推广总览与告警", prewarm_promotion, state)
                    history = HistoricalReportPrewarm(
                        state.homepage_preparations.values(), OVERVIEW_PREWARM_INTERVAL
                    )
                    start_prewarm(
                        "aftersales",
                        "售后默认报告",
                        partial(prewarm_aftersales_overview, history=history),
                        state.aftersales_overview_cache,
                        None,
                    )
                    try:
                        yield
                    finally:
                        tasks.cancel_scope.cancel()
            else:
                yield
        finally:
            for preparation in application.state.homepage_preparations.values():
                preparation.on_version_change(None)
                preparation.failed()
            await application.state.assistant_resources.aclose()
            if application.state.engine is not None:
                application.state.engine.dispose()
            logger.info("API 已停止")

    application = FastAPI(title="拼多多运营平台 API", version="0.1.0", lifespan=lifespan)
    application.state.auth_settings = configured
    protect_auth_access_logs()
    application.state.assistant_settings = configured
    application.state.assistant_lock = asyncio.Semaphore(configured.assistant_max_concurrent)
    application.state.assistant_agent_lock = asyncio.Lock()
    application.state.assistant_requests = deque()
    application.state.engine = None
    # 首页宽查询仅用一个冷算名额；已命中结果和普通筛选不占此名额。
    state = application.state
    state.homepage_preparation_enabled = configured.app_env == "production"
    homepage_slot = state.homepage_build_slot = Lock()
    state.homepage_preparations = {
        domain: HomepagePreparation() for domain in ("products", "promotion", "aftersales")
    }
    state.product_overview_cache = DefaultOverviewCache(compute_slot=homepage_slot)
    state.product_scoped_overview_cache = DefaultOverviewCache(
        max_entries=4, max_total_bytes=512 * 1024
    )
    state.product_daily_overview_cache = DefaultOverviewCache(compute_slot=homepage_slot)
    state.product_risk_cache = DefaultOverviewCache(compute_slot=homepage_slot)
    # 商品卡进入后只按需计算两个默认目录；当前实测经营目录约 1.2 MB、评分目录约 17 KB。
    state.product_directory_cache = DefaultOverviewCache(
        max_entries=2, max_bytes=2 * 1024 * 1024, compute_slot=Lock()
    )
    state.promotion_product_display_cache = DefaultOverviewCache(compute_slot=homepage_slot)
    state.promotion_homepage_cache = DefaultOverviewCache(max_entries=2, compute_slot=homepage_slot)
    # 实测493个商品的完整SOP约956KB压缩结果；筛选/清单独立于首页准备名额。
    state.promotion_diagnosis_cache = DefaultOverviewCache(
        max_entries=3,
        max_bytes=2 * 1024 * 1024,
        max_total_bytes=3 * 1024 * 1024,
        compute_slot=Lock(),
        wait_seconds=PAGE_READ_WAIT_SECONDS,
    )
    state.aftersales_overview_cache = AftersalesCache(compute_slot=homepage_slot)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=configured.cors_origins,
        allow_methods=["GET"],
        allow_headers=["Content-Type"],
    )

    @application.middleware("http")
    async def identify_request(request: Request, call_next):
        """生成内部请求标识；输入请求和下游调用，输出附带标识的响应。"""
        request.state.request_id = str(uuid4())
        request.state.started_at = perf_counter()
        request.state.database_metrics = {}
        metric_token = request_database_metrics.set(request.state.database_metrics)
        try:
            try:
                await to_thread.run_sync(authorize_request, request, configured)
            except AuthError as error:
                response = error_response(request, error.status, error.code, "请登录后继续使用")
            else:
                response = await call_next(request)
        finally:
            request_database_metrics.reset(metric_token)
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith("/api/v1/auth/") or configured.auth_mode == "feishu":
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def error_response(request: Request, status: int, code: str, message: str):
        return JSONResponse(
            status_code=status,
            content={
                "error": {
                    "code": code,
                    "message": message,
                    "request_id": getattr(request.state, "request_id", "unavailable"),
                }
            },
        )

    @application.exception_handler(HTTPException)
    async def handle_http_error(request: Request, error: HTTPException):
        message = "接口不存在" if error.status_code == 404 else "请求无法处理"
        return error_response(request, error.status_code, "HTTP_ERROR", message)

    @application.exception_handler(AuthError)
    async def handle_auth_error(request: Request, error: AuthError):
        return error_response(request, error.status, error.code, "登录暂不可用，请稍后重试")

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, error: RequestValidationError):
        return error_response(request, 422, "VALIDATION_ERROR", "请求参数不符合接口要求")

    @application.exception_handler(BoardError)
    async def handle_board_error(request: Request, error: BoardError):
        if error.code == "HOMEPAGE_PREPARING":
            return error_response(request, 503, error.code, "新版经营数据正在准备，请稍后重试")
        database_response = handle_database_error(request, error)
        if database_response is not None:
            return database_response
        return error_response(
            request, error.status, error.code, "经营数据暂不可用，请核对数据状态或重试"
        )

    @application.exception_handler(SalesError)
    async def handle_sales_error(request: Request, error: SalesError):
        database_response = handle_database_error(request, error)
        if database_response is not None:
            return database_response
        return error_response(
            request, error.status, error.code, "店铺销售暂不可用，请检查来源状态或重试"
        )

    @application.exception_handler(SQLAlchemyError)
    @application.exception_handler(psycopg.Error)
    @application.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, error: Exception):
        database_response = handle_database_error(request, error)
        if database_response is not None:
            return database_response
        logger.error(
            "请求处理失败 request_id=%s type=%s",
            getattr(request.state, "request_id", "unavailable"),
            type(error).__name__,
        )
        return error_response(request, 500, "INTERNAL_ERROR", "服务暂时不可用")

    def handle_database_error(request: Request, error: Exception):
        """分类已识别的数据库异常；日志仅含请求/路由模板、异常类型及实测耗时。"""
        if isinstance(error, (BoardError, SalesError)) and error.code != "DATABASE_UNAVAILABLE":
            return None
        failure = classify_database_failure(error)
        if failure is None:
            return None
        metrics = getattr(request.state, "database_metrics", {})
        elapsed = (perf_counter() - getattr(request.state, "started_at", perf_counter())) * 1000
        logger.warning(
            "数据库请求失败 request_id=%s path=%s code=%s type=%s stage=%s "
            "request_elapsed_ms=%.2f sql_elapsed_ms=%s sql_total_ms=%s",
            getattr(request.state, "request_id", "unavailable"),
            getattr(request.scope.get("route"), "path", "unmatched"),
            failure.code,
            failure.exception_types,
            failure.stage,
            elapsed,
            round(metrics["sql_elapsed_ms"], 2) if "sql_elapsed_ms" in metrics else "unavailable",
            round(metrics["sql_total_ms"], 2) if "sql_total_ms" in metrics else "unavailable",
        )
        return error_response(request, failure.status, failure.code, "经营数据暂不可用，请稍后重试")

    application.include_router(assistant_router)
    application.include_router(auth_router)
    application.include_router(router)
    application.include_router(products_router)
    application.include_router(promotion_router)
    application.include_router(sales_router)
    application.include_router(aftersales_router)
    application.include_router(weather_router)
    application.include_router(data_status_router)
    application.include_router(published_versions_router)

    @application.get("/health/homepage-preparation", include_in_schema=False)
    async def homepage_preparation():
        """供候选实例切流前检查各域最近核验的准备结果，不占数据库或业务线程。"""
        ready = all(group.ready() for group in application.state.homepage_preparations.values())
        return {"status": "ready" if ready else "preparing"}

    return application


app = create_app()
