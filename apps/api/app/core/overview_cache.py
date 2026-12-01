"""按总览范围分配实例，限制已发布结果的条数及单条容量。"""

from collections import OrderedDict
from collections.abc import Callable, Hashable
from concurrent.futures import Future, wait
from contextlib import contextmanager, nullcontext
from threading import Lock
from time import perf_counter


class CacheWaitTimeout(TimeoutError):
    """本次请求的缓存冷算排队时间已用完。"""


class DefaultOverviewCache:
    """按已校验的版本与查询键复用结果；限制条数、单条及可选总字节预算。"""

    MAX_BYTES = 512 * 1024

    def __init__(
        self,
        *,
        max_entries: int = 1,
        max_bytes: int = MAX_BYTES,
        max_total_bytes: int | None = None,
        compute_slot=None,
        wait_seconds: float | None = None,
    ):
        self._lock = Lock()
        self._compute_slot = compute_slot
        self._wait_seconds = wait_seconds
        self._computing: dict[Hashable, Future[bytes]] = {}
        self._entries: OrderedDict[Hashable, bytes] = OrderedDict()
        self._max_entries = max_entries
        self.max_bytes = max_bytes
        self._max_total_bytes = max_total_bytes

    def _get(self, key):
        if key in self._entries:
            self._entries.move_to_end(key)
            return self._entries[key]
        return None

    def _put(self, key, data):
        if len(data) > self.max_bytes:
            return
        self._entries[key] = data
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries or (
            self._max_total_bytes is not None
            and sum(map(len, self._entries.values())) > self._max_total_bytes
        ):
            self._entries.popitem(last=False)

    def get(self, key: Hashable) -> bytes | None:
        with self._lock:
            return self._get(key)

    def contains(self, key: Hashable) -> bool:
        with self._lock:
            return key in self._entries

    def put(self, key: Hashable, data: bytes) -> None:
        with self._lock:
            self._put(key, data)

    @contextmanager
    def _compute_admission(self, deadline):
        slot = self._compute_slot
        if deadline is None:
            with slot or nullcontext():
                yield
            return
        remaining = deadline - perf_counter()
        if remaining <= 0 or (slot is not None and not slot.acquire(timeout=remaining)):
            raise CacheWaitTimeout
        try:
            if perf_counter() >= deadline:
                raise CacheWaitTimeout
            yield
        finally:
            if slot is not None:
                slot.release()

    def get_or_compute(
        self, key: Hashable, compute: Callable[[], bytes], *, deadline: float | None = None
    ) -> bytes:
        """同键共算；取调用者的绝对截止和实例等待上限中较早者，等候时不占数据库。"""
        if self._wait_seconds is not None:
            limit = perf_counter() + self._wait_seconds
            deadline = min(deadline, limit) if deadline is not None else limit
        while True:
            with self._lock:
                cached = self._get(key)
                if cached is not None:
                    return cached
                pending = self._computing.get(key)
                if pending is None:
                    pending = self._computing[key] = Future()
                    break
            try:
                if deadline is not None:
                    done, _ = wait((pending,), timeout=max(0, deadline - perf_counter()))
                    if not done:
                        raise CacheWaitTimeout
                return pending.result()
            except CacheWaitTimeout:
                # 有期限的首个请求未获名额即退出；后台准备仍可接手实际尚未开始的计算。
                if deadline is None:
                    continue
                raise
            except Exception:
                if self._compute_slot is not None or deadline is not None:
                    # 首页同批请求共用失败；下一次巡检或新请求再试，不逐个重跑宽查询。
                    raise
                # 普通临时筛选沿用原有的等待者重试。
                continue
        try:
            with self._compute_admission(deadline):
                data = compute()
                with self._lock:
                    self._put(key, data)
                    del self._computing[key]
                    pending.set_result(data)
            return data
        except BaseException as exc:
            with self._lock:
                del self._computing[key]
                pending.set_exception(exc)
            raise


class PreparationError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class HomepagePreparation:
    """一个业务域最近核验的版本与必需缓存键；就绪查询只读内存。"""

    def __init__(self):
        self._lock = Lock()
        self._version = None
        self._entries = None
        self._valid_while = None
        self._failure_code = None
        self._wake = None

    def _status(self):
        if self._entries is None:
            return self._failure_code or "preparing"
        if self._valid_while is not None and not self._valid_while():
            return self._failure_code or "preparing"
        oversized = False
        for cache, key, size in self._entries:
            if cache.contains(key):
                continue
            if size > cache.max_bytes:
                oversized = True
            else:
                return self._failure_code or "preparing"
        return "uncached" if oversized else "ready"

    def ready(self):
        with self._lock:
            return self._failure_code is None and self._status() == "ready"

    def _observe(self, version):
        if self._version != version:
            self._version = version
            self._entries = None
            self._failure_code = None
        return self._status()

    def observe(self, version):
        """请求或巡检看见新快照时，立即撤销旧版本的就绪状态。"""
        with self._lock:
            wake = self._wake if version != self._version else None
            status = self._observe(version)
        if wake is not None:
            wake()
        return status

    def on_version_change(self, wake):
        with self._lock:
            self._wake = wake

    def needs_build(self, version):
        with self._lock:
            if self._observe(version) in ("ready", "uncached"):
                self._failure_code = None  # 巡检重新核到同版且结果仍在，恢复严格就绪。
                return False
            return True

    def publish(self, version, entries, *, valid_while=None):
        """新版本的全部适用结果均在容量内才报告就绪；允许确无经营范围的空组。"""
        with self._lock:
            if self._version != version:
                raise PreparationError("PREPARATION_SUPERSEDED")
            self._entries = tuple(entries)
            self._valid_while = valid_while
            self._failure_code = None
            if self._status() == "preparing":
                self._entries = None
                raise PreparationError("PREPARATION_RESULT_UNAVAILABLE")

    def failed(self, code=None):
        with self._lock:
            # 暂时借不到连接或读取超时，仍允许前台在自己核实同版后读取已完成结果。
            if code not in ("DATABASE_BUSY", "DATABASE_UNAVAILABLE", "QUERY_TIMEOUT"):
                self._entries = None
            self._failure_code = code
