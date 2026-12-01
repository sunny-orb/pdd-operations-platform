"""固定时点变化接收及每周对账，复用来源读取及项目互斥锁。"""

import json
import time
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa

from app.jobs.gap_repair import DailyGapRepair
from app.jobs.source_monitor import fingerprint
from app.modules.data_status.catalog import job_for
from app.modules.data_status.checkpoint_store import (
    CheckpointStore,
    read_legacy_tasks,
    recover_interrupted_checks,
)
from app.modules.data_status.failure_codes import SYNC_FAILURE_CODES, safe_failure_code
from app.modules.data_status.schedule_policy import (
    FEISHU_SOURCES,
    FEISHU_TIMES,
    RECONCILIATION_RETRY_SECONDS,
    RECONCILIATION_SOURCES,
    RECONCILIATION_TIME,
    WAREHOUSE_TIMES,
    due_sources,
    first_reconciliation,
    late_day_check_at,
    late_receipt_day,
    next_reconciliation,
    pending_daily_receipt,
    source_retry_at,
    source_times,
    unconfirmed_receipt,
)
from app.modules.data_status.timeliness import direct_day_check
from app.modules.database_residency import deferred_reason


def _ordinary_slot(prior, slot, started):
    if slot is None:
        return False
    if prior.get("scheduled_slot_at") != slot:
        return True
    interrupted = (
        prior.get("check_status") == "checking" or prior.get("error_code") == "MAINTENANCE_DEFERRED"
    )
    return (
        interrupted
        and started >= prior["checked_at"] + timedelta(minutes=20)
        and prior["scheduled_attempts"] < 2
    )


def _needs_receipt(prior, digest, legacy, now):
    if not digest:
        return False
    if digest != prior.get("accepted_fingerprint") or unconfirmed_receipt(prior):
        return True
    if prior.get("sync_status"):
        return prior["sync_status"] in ("failed", "running")
    return bool(
        legacy
        and (
            legacy["status"] in ("failed", "abandoned", "cancelled")
            or legacy["status"] == "running"
            and legacy["lease_expires_at"] <= now
        )
    )


def _probe(read, clock):
    tick = time.monotonic()
    try:
        value = read()
        if not isinstance(value, dict) or len(json.dumps(value, default=str)) > 16000:
            raise ValueError("INVALID_OBSERVATION")
        stamp = clock()
        evidence = {
            "observation": value,
            "observed_fingerprint": fingerprint(value),
            "observed_at": stamp,
        }
        if value.get("basis") in ("warehouse_web_metadata", "warehouse_web_page"):
            evidence.update(web_updated_at=value["updated_at"], web_checked_at=stamp)
        return dict(
            checked_at=stamp,
            check_status="succeeded",
            error_code=None,
            duration_ms=int((time.monotonic() - tick) * 1000),
            **evidence,
        )
    except Exception as exc:
        return dict(
            checked_at=clock(),
            check_status="failed",
            error_code=(
                "WAREHOUSE_WEB_LOGIN_REQUIRED"
                if getattr(exc, "code", None) == "WAREHOUSE_WEB_LOGIN_REQUIRED"
                else "CHECK_FAILED"
            ),
            duration_ms=int((time.monotonic() - tick) * 1000),
        )


def _log_reconciliation(code, cycle_at, status, finished_at, error, failure_category=None):
    print(
        json.dumps(
            dict(
                event="source_reconciliation",
                source_id=code,
                cycle_at=cycle_at.isoformat(),
                status=status,
                finished_at=finished_at.isoformat(),
                error_code=error,
                failure_category=failure_category,
            ),
            ensure_ascii=False,
        ),
        flush=True,
    )


def _reconciliation_slot(store, c, code, cycle, now, sunday_time, retry_seconds):
    if cycle is None:
        cycle = dict(cycle_at=first_reconciliation(now, sunday_time), status="waiting")
        with c.begin():
            store.write_reconciliation(c, code, **cycle)
    if cycle["status"] == "running":
        # 当前持有项目锁，旧执行者已中断。真实结束时刻未知，以发现时刻起算。
        with c.begin():
            store.write_reconciliation(
                c, code, status="failed", last_finished_at=now, error_code="WORKER_LOST"
            )
        _log_reconciliation(code, cycle["cycle_at"], "failed", now, "WORKER_LOST")
        return None
    due_at = next_reconciliation(cycle, sunday_time, retry_seconds)
    if now < due_at:
        return None
    return due_at if cycle["status"] == "succeeded" else cycle["cycle_at"]


def run_scheduled_sources(
    engine,
    probes,
    synchronize,
    *,
    now=None,
    clock=None,
    warehouse_times=WAREHOUSE_TIMES,
    feishu_times=FEISHU_TIMES,
    reconciliation_time=RECONCILIATION_TIME,
    reconciliation_retry_seconds=RECONCILIATION_RETRY_SECONDS,
    force=False,
    gap_candidates=None,
):
    """接收器在持锁连接上串行处理范围；同轮普通与对账共享下载和前后标记。"""
    clock = clock or (lambda: now or datetime.now(UTC))
    started = clock()
    slots = due_sources(started, warehouse_times, feishu_times)
    if not probes.keys() <= set((*RECONCILIATION_SOURCES, *FEISHU_SOURCES)):
        raise ValueError("INVALID_SCHEDULE_SCOPE")
    store = CheckpointStore(engine)
    with store.locked() as c:
        if c is None:
            return {"status": "already_running", "checked": 0}
        previous = store.read(c)
        if not force:
            with c.begin():
                recover_interrupted_checks(c, store.table, previous, probes, started)
        cycles = store.read(c, store.reconciliations) if not force else {}
        with c.begin():
            legacy_tasks = read_legacy_tasks(c) if cycles else {}
        observed, selected, ordinary, weekly = {}, [], {}, {}
        regular_codes = set()
        direct_arrivals = {}
        late_checks = set()
        gaps = DailyGapRepair(None if force else gap_candidates, warehouse_times, clock)

        def observe(code, *, ordinary_check, receipt_target=None):
            if ordinary_check:
                with c.begin():
                    store.write(
                        c, code, checked_at=clock(), check_status="checking", error_code=None
                    )
            value = _probe(probes[code], clock)
            day_check = direct_day_check(value, value["checked_at"]) if receipt_target else None
            arrived = bool(day_check and day_check[:2] == (receipt_target, True))
            with c.begin():
                store.write(c, code, timing_only=not ordinary_check, **value)
                if arrived:
                    # 首次见数和待验接收一起提交，进程中断后仍能按同一业务日恢复。
                    store.write_pending_daily_receipt(c, code, receipt_target)
                    store.write(
                        c,
                        code,
                        sync_status="running",
                        sync_started_at=value["checked_at"],
                        sync_finished_at=None,
                    )
            return value, arrived

        for code in probes:
            slot = slots.get(code)
            prior = previous.get(code, {})
            if not force and prior.get("sync_status") == "running":
                # 拿到项目锁后，遗留运行态的执行者已中断。以发现时刻作为重试起点。
                with c.begin():
                    store.write(
                        c,
                        code,
                        sync_status="failed",
                        sync_finished_at=started,
                        error_code="SYNC_FAILED",
                    )
                prior = dict(prior, sync_status="failed", sync_finished_at=started)
            fixed = _ordinary_slot(prior, slot, started)
            retry_at = source_retry_at(prior, now=started)
            late_check_at = late_day_check_at(code, prior, started, warehouse_times)
            late_due = late_check_at is not None and started >= late_check_at
            cycle = cycles.get(code)
            weekly_retry_at = (
                next_reconciliation(cycle, reconciliation_time, reconciliation_retry_seconds)
                if cycle and cycle["status"] in ("failed", "deferred")
                else None
            )
            cooling_down = any(
                due_at is not None and started < due_at for due_at in (retry_at, weekly_retry_at)
            )
            # 旧监测来源的检查重试由 monitor 执行，本入口只接管它的周对账。
            regular = force or (
                not cooling_down
                and (
                    fixed
                    or retry_at is not None
                    and bool(source_times(code, warehouse_times, feishu_times))
                    or late_due
                )
            )
            weekly_slot = (
                _reconciliation_slot(
                    store,
                    c,
                    code,
                    cycle,
                    started,
                    reconciliation_time,
                    reconciliation_retry_seconds,
                )
                if not force and not cooling_down and code in RECONCILIATION_SOURCES
                else None
            )
            if not cooling_down:
                gaps.plan(c, code, prior, started, cycle, weekly_slot)
            if not regular and weekly_slot is None and code not in gaps.dates:
                continue
            if regular:
                regular_codes.add(code)
            with c.begin():
                if regular and fixed and not force:
                    same = prior.get("scheduled_slot_at") == slot
                    store.write(
                        c,
                        code,
                        checked_at=clock(),
                        check_status="checking",
                        scheduled_slot_at=slot,
                        scheduled_attempts=prior["scheduled_attempts"] + 1 if same else 1,
                    )
                if weekly_slot is not None:
                    weekly[code] = (weekly_slot, clock())
                    first_task = {}
                    if not cycle or cycle["last_attempt_at"] is None:
                        first_task["legacy_task_id"] = c.scalar(
                            sa.text("""
                                SELECT id FROM public.task_runs WHERE job_code=:job
                                ORDER BY queued_at DESC,id DESC LIMIT 1
                            """),
                            {"job": job_for(code)},
                        )
                    store.write_reconciliation(
                        c,
                        code,
                        cycle_at=weekly_slot,
                        status="running",
                        last_attempt_at=weekly[code][1],
                        last_finished_at=None,
                        **first_task,
                    )
            confirming = pending_daily_receipt(prior) is not None
            target = late_receipt_day(code, prior, started) if regular else None
            before, arrived = observe(code, ordinary_check=regular, receipt_target=target)
            observed[code] = before
            digest = before.get("observed_fingerprint")
            if regular and confirming and not arrived and before["check_status"] == "succeeded":
                # 保留原接收标记。实查业务日仍不稳定时，下一轮只继续确认。
                with c.begin():
                    store.write(c, code, error_code="SOURCE_CHANGED_DURING_SYNC")
            just_late_check = late_due and not fixed and retry_at is None
            if not force and (just_late_check or confirming and not fixed):
                late_checks.add(code)
            if (
                force
                or arrived
                or (
                    regular
                    and not confirming
                    and not just_late_check
                    and _needs_receipt(prior, digest, legacy_tasks.get(code), started)
                )
            ):
                ordinary[code] = before["checked_at"] if arrived else clock()
                if arrived:
                    direct_arrivals[code] = target
                else:
                    with c.begin():
                        store.write(
                            c,
                            code,
                            sync_status="running",
                            sync_started_at=ordinary[code],
                            sync_finished_at=None,
                        )
            if code in gaps.dates and not digest:
                with c.begin():
                    gaps.finish(c, code, False)
                del gaps.dates[code]
            if code in ordinary or code in weekly or code in gaps.dates:
                selected.append(code)
        if not observed:
            if gaps.failures:
                count = len(gaps.failures)
                return {"status": "partial", "checked": count, "failed": count, "sources": []}
            return {"status": "checked", "checked": 0, "sources": []}
        only_late_checks = not selected and late_checks == observed.keys()
        results = {}
        if not only_late_checks:
            try:
                repair_options = (
                    {"repair_dates": gaps.dates, "repair_only": gaps.dates.keys() - ordinary.keys()}
                    if gaps.dates
                    else {}
                )
                results = synchronize(tuple(selected), c, **repair_options)
            except Exception as exc:
                reason = deferred_reason(exc)
                results = (
                    {"_deferred": {code: reason for code in selected}}
                    if reason
                    else {"_processing_failed": True}
                )
        deferred = results.get("_deferred", {})
        weekly_failed = set()
        for code in selected:
            before = observed[code]
            accepted = before.get("observed_fingerprint")
            succeeded = bool(results.get(code)) and code not in deferred
            after = observe(code, ordinary_check=code in ordinary)[0] if succeeded else {}
            finished = clock()
            direct_day = direct_arrivals.get(code)
            confirmed = direct_day_check(after, finished) if direct_day else None
            stable = bool(accepted and after.get("observed_fingerprint") == accepted)
            prior = previous.get(code, {})
            confirming = pending_daily_receipt(prior) is not None
            stable_ordinary = stable and (
                (direct_day is None and not confirming)
                or bool(confirmed and confirmed[:2] == (direct_day, True))
            )
            with c.begin():
                gaps.finish(c, code, stable)
                if code in ordinary:
                    if code in deferred:
                        store.write(
                            c,
                            code,
                            sync_status=prior.get("sync_status"),
                            sync_started_at=prior.get("sync_started_at"),
                            sync_finished_at=prior.get("sync_finished_at"),
                            error_code=deferred[code],
                        )
                    else:
                        values = dict(
                            sync_status="succeeded" if succeeded else "failed",
                            sync_finished_at=finished,
                        )
                        if stable_ordinary:
                            values.update(accepted_fingerprint=accepted, accepted_at=finished)
                            if direct_day:
                                store.write_pending_daily_receipt(c, code, None)
                        if not succeeded:
                            values["error_code"] = safe_failure_code(
                                results.get("_errors", {}).get(code)
                            )
                        elif not stable_ordinary and after.get("observed_fingerprint"):
                            values["error_code"] = "SOURCE_CHANGED_DURING_SYNC"
                        store.write(c, code, **values)
                if code in weekly:
                    weekly_slot, attempted = weekly[code]
                    if stable and code not in ordinary and not confirming:
                        # 稳定证据可接受，但只关闭已确认解决的普通失败。
                        values = dict(after, accepted_fingerprint=accepted, accepted_at=finished)
                        if prior.get("error_code") not in (
                            None,
                            "CHECK_FAILED",
                            "WAREHOUSE_WEB_LOGIN_REQUIRED",
                        ):
                            values["error_code"] = prior["error_code"]
                        if prior.get("observed_fingerprint") == accepted:
                            if prior.get("sync_status") in ("failed", "running"):
                                values.update(
                                    sync_status="succeeded",
                                    sync_started_at=attempted,
                                    sync_finished_at=finished,
                                )
                            if prior["error_code"] in SYNC_FAILURE_CODES | {
                                "SOURCE_CHANGED_DURING_SYNC"
                            }:
                                values["error_code"] = None
                        store.write(c, code, **values)
                    error = (
                        deferred[code]
                        if code in deferred
                        else "SYNC_FAILED"
                        if not succeeded
                        else None
                        if stable
                        else before["error_code"]
                        or after["error_code"]
                        or "SOURCE_CHANGED_DURING_SYNC"
                    )
                    status = "deferred" if code in deferred else "failed" if error else "succeeded"
                    success = {"last_success_at": finished} if stable else {}
                    store.write_reconciliation(
                        c,
                        code,
                        status=status,
                        last_finished_at=finished,
                        error_code=error,
                        **success,
                    )
            if code in weekly:
                _log_reconciliation(
                    code,
                    weekly_slot,
                    status,
                    finished,
                    error,
                    safe_failure_code(results.get("_errors", {}).get(code))
                    if not succeeded and code not in deferred
                    else None,
                )
                if status == "failed":
                    weekly_failed.add(code)
        if not only_late_checks:
            from app.modules.data_status.history_coverage import refresh_history_coverage
            from app.modules.data_status.repository import refresh_platform_snapshots

            refresh_platform_snapshots(c)
            refresh_history_coverage(
                c, now=clock(), warehouse_times=warehouse_times, feishu_times=feishu_times
            )
        current = store.read(c)
        failures = (
            gaps.failures
            | weekly_failed
            | {
                code
                for code in regular_codes
                if current[code]["check_status"] == "failed"
                or current[code].get("error_code") in SYNC_FAILURE_CODES
            }
        )
        pending = sum(
            current[code].get("error_code") == "SOURCE_CHANGED_DURING_SYNC"
            for code in regular_codes
        )
        processing_failed = bool(results.get("_processing_failed"))
        return {
            "status": "deferred"
            if deferred
            else "partial"
            if failures or pending or processing_failed
            else "checked",
            "checked": len(observed),
            "failed": len(failures),
            "pending": pending + len(deferred),
            "sources": selected,
            "processing_failed": processing_failed,
        }
