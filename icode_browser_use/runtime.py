# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Session-scoped browser registry: owner-level action ledger, fail-fast concurrency, and quota enforcement."""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .egress import redact_text
from .policy import BrowserConfig, Owner, OwnerKey
from .protocol import ActionRecord, BrowserDriver, BrowserError, BrowserStateCache

logger = logging.getLogger(__name__)

DriverFactory = Callable[[Owner, BrowserConfig], BrowserDriver]
_State = Literal["STARTING", "READY", "CLOSING", "CLOSED"]
OWNER_LEDGER_CAPACITY = 32


def _set_event() -> asyncio.Event:
    ev = asyncio.Event()
    ev.set()
    return ev


class OwnerActionLedger:
    """Owner-scoped bounded ring of recent unresolved unknown actions surviving close and reopen.

    Deduplicates by ``(run_id, seq)`` (falling back to a unique slot if ``run_id`` is empty).
    Stores sanitized metadata ONLY (never raw URLs, input values, or page text).
    Evicts the oldest entry when capacity is reached so diagnostics stay bounded without locking writes.
    """

    def __init__(self, *, max_records: int = OWNER_LEDGER_CAPACITY) -> None:
        self._max_records = max_records
        self._unknown_by_key: dict[tuple[Any, ...], ActionRecord] = {}
        self._anon_seq = 0

    def unresolved(self) -> tuple[ActionRecord, ...]:
        return tuple(self._unknown_by_key.values())

    def record_unknown(self, rec: ActionRecord) -> None:
        if rec.run_id:
            dedupe_key: tuple[Any, ...] = (rec.run_id, rec.seq)
        else:
            # Never overwrite distinct actions that lacked run_id (fail-safe unique slot).
            self._anon_seq += 1
            dedupe_key = ("__missing_run__", self._anon_seq, rec.seq, rec.op)
        sanitized = ActionRecord(
            seq=rec.seq,
            op=redact_text(rec.op, max_chars=48),
            dispatch="unknown",
            readback=rec.readback,
            run_id=redact_text(rec.run_id, max_chars=48),
            tab_id=redact_text(rec.tab_id, max_chars=48),
            phase=redact_text(rec.phase, max_chars=48),
            reason=redact_text(rec.reason, max_chars=120),
            instance_gen=rec.instance_gen,
        )
        if dedupe_key in self._unknown_by_key:
            self._unknown_by_key[dedupe_key] = sanitized
            return
        if len(self._unknown_by_key) >= self._max_records:
            del self._unknown_by_key[next(iter(self._unknown_by_key))]
        self._unknown_by_key[dedupe_key] = sanitized


def _default_driver_factory(owner: Owner, config: BrowserConfig) -> BrowserDriver:
    from .driver import create_chrome_driver

    return create_chrome_driver(owner, config)


@dataclass(eq=False)
class _Instance:
    owner: Owner
    driver: BrowserDriver
    instance_gen: int
    state: _State = "STARTING"


@dataclass
class _Slot:
    busy: bool = False
    done_event: asyncio.Event = field(default_factory=_set_event)
    close_requested: bool = False
    close_deadline: float | None = None
    next_instance_gen: int = 1
    current: _Instance | None = None
    start_task: asyncio.Task[None] | None = None
    ledger: OwnerActionLedger = field(default_factory=OwnerActionLedger)
    cleanup_warning: str = ""
    blocked_unclosed: bool = False


def _merge_warnings(primary: str, secondary: str) -> str:
    if not primary:
        return secondary
    if not secondary or secondary in primary:
        return primary
    if primary in secondary:
        return secondary
    return f"{primary}; {secondary}"


class BrowserRegistry:
    """Owns Chrome instances per ``OwnerKey`` with fail-fast concurrency and confirmed-exit quota release."""

    def __init__(self, factory: DriverFactory = _default_driver_factory, config: BrowserConfig | None = None) -> None:
        self._factory = factory
        self.config = config if config is not None else BrowserConfig.from_env()
        self._slots: dict[OwnerKey, _Slot] = {}
        self._quota: set[_Instance] = set()
        self._atexit_registered = False
        self._shutting_down = False

    def _sync_atexit(self) -> None:
        if self._quota and not self._atexit_registered:
            atexit.register(self.terminate_all_sync)
            self._atexit_registered = True
        elif not self._quota and self._atexit_registered:
            atexit.unregister(self.terminate_all_sync)
            self._atexit_registered = False

    def configure(self, *, factory: DriverFactory | None = None, config: BrowserConfig | None = None) -> None:
        if factory is not None:
            self._factory = factory
        if config is not None:
            self.config = config

    @property
    def active_quota_count(self) -> int:
        return len(self._quota)

    def ledger_for(self, key: OwnerKey) -> OwnerActionLedger:
        slot = self._slots.setdefault(key, _Slot())
        return slot.ledger

    def slot_keys(self) -> frozenset[OwnerKey]:
        return frozenset(self._slots.keys())

    def has_live_instance(self, key: OwnerKey) -> bool:
        slot = self._slots.get(key)
        return slot is not None and (slot.current is not None or slot.blocked_unclosed)

    def begin_shutdown(self) -> None:
        self._shutting_down = True
        for slot in list(self._slots.values()):
            slot.close_requested = True
            if slot.start_task is not None and not slot.start_task.done():
                slot.start_task.cancel()

    def peek_state(self, key: OwnerKey) -> BrowserStateCache | None:
        slot = self._slots.get(key)
        if slot is None:
            return None
        unresolved = slot.ledger.unresolved()
        inst = slot.current
        if inst is None or inst.state not in {"STARTING", "READY"} or not inst.driver.is_open:
            driver_warn = ""
            if inst is not None and not inst.driver.exit_confirmed:
                driver_warn = inst.driver.peek_state().cleanup_warning
            warning = _merge_warnings(slot.cleanup_warning, driver_warn)
            if unresolved or warning or slot.blocked_unclosed:
                return BrowserStateCache(
                    open_tabs=(),
                    unknown_actions=unresolved,
                    cleanup_warning=warning,
                    running=False,
                    close_unconfirmed=slot.blocked_unclosed,
                    browser_open=False,
                )
            return None
        cache = inst.driver.peek_state()
        merged_unknowns = unresolved if unresolved else cache.unknown_actions
        warning = _merge_warnings(slot.cleanup_warning, cache.cleanup_warning)
        return BrowserStateCache(
            open_tabs=cache.open_tabs,
            pending_dialog=cache.pending_dialog,
            unknown_actions=merged_unknowns,
            cleanup_warning=warning,
            running=slot.busy,
            close_unconfirmed=slot.blocked_unclosed,
            browser_open=True,
        )

    @staticmethod
    def _raise_if_blocked(slot: _Slot) -> None:
        if slot.blocked_unclosed:
            raise BrowserError(
                "unavailable",
                "Previous browser instance could not be confirmed exited; refusing to overwrite slot.",
                cleanup_warning=slot.cleanup_warning,
            )

    async def run[T](
        self,
        owner: Owner,
        fn: Callable[[BrowserDriver], Awaitable[T]],
        *,
        lazy_start: bool = False,
    ) -> T:
        if self._shutting_down:
            raise BrowserError("cancelled", "Browser session is shutting down.")
        key = owner.key
        slot = self._slots.setdefault(key, _Slot()) if lazy_start else self._slots.get(key)
        if slot is not None:
            self._raise_if_blocked(slot)
            if slot.busy or slot.close_requested:
                raise BrowserError(
                    "unavailable",
                    "Owner browser is busy with another operation; wait for it to finish.",
                )
        if slot is None or (not lazy_start and (slot.current is None or slot.current.state != "READY")):
            raise BrowserError("not_found", "No browser is open; call browser_open first.")
        slot.busy = True
        slot.done_event.clear()
        try:
            inst = await self._acquire(slot, owner, lazy_start=lazy_start)
            return await fn(inst.driver)
        finally:
            try:
                cur = slot.current
                if (
                    cur is not None
                    and cur.state in {"STARTING", "READY"}
                    and (cur.driver.is_tainted or self._shutting_down or slot.close_requested)
                ):
                    if cur.driver.is_tainted:
                        logger.warning("Recycling unhealthy browser instance for %s", key)
                    cur.state = "CLOSING"
                    await self._force_close(slot, cur, deadline=slot.close_deadline)
            finally:
                if not self._shutting_down:
                    slot.close_requested = False
                slot.close_deadline = None
                slot.busy = False
                slot.done_event.set()

    async def _acquire(self, slot: _Slot, owner: Owner, *, lazy_start: bool) -> _Instance:
        self._raise_if_blocked(slot)
        cur = slot.current
        if cur is not None and cur.state == "READY" and cur.driver.is_open and not cur.driver.is_tainted:
            return cur
        if cur is not None and (not cur.driver.is_open or cur.driver.is_tainted):
            await self._finalize_dead(slot, cur)
            self._raise_if_blocked(slot)
        if self._shutting_down or slot.close_requested:
            raise BrowserError("cancelled", "Browser was closed while starting.")
        if not lazy_start:
            raise BrowserError("not_found", "No browser is open; call browser_open first.")
        if len(self._quota) >= self.config.max_instances:
            raise BrowserError("unavailable", "Browser instance quota reached; close an existing browser first.")
        gen = slot.next_instance_gen
        slot.next_instance_gen += 1
        driver = self._factory(owner, self.config)
        driver.bind_owner_ledger(slot.ledger.record_unknown, gen)
        inst = _Instance(owner=owner, driver=driver, instance_gen=gen, state="STARTING")
        slot.current = inst
        self._quota.add(inst)
        self._sync_atexit()
        start_task: asyncio.Task[None] = asyncio.create_task(driver.start())
        slot.start_task = start_task
        try:
            await asyncio.wait_for(start_task, timeout=self.config.start_timeout)
        except asyncio.CancelledError:
            inst.state = "CLOSING"
            await self._force_close(slot, inst)
            cur_task = asyncio.current_task()
            if cur_task is not None and cur_task.cancelling() > 0:
                raise
            if slot.close_requested or self._shutting_down:
                raise BrowserError("cancelled", "Browser was closed while starting.") from None
            raise
        except TimeoutError as exc:
            inst.state = "CLOSING"
            await self._force_close(slot, inst)
            raise BrowserError(
                "timeout",
                f"Browser startup timed out after {self.config.start_timeout:g}s while waiting for DevTools.",
                cleanup_warning=slot.cleanup_warning,
            ) from exc
        except BaseException:
            inst.state = "CLOSING"
            await self._force_close(slot, inst)
            raise
        finally:
            if slot.start_task is start_task:
                slot.start_task = None
            if not start_task.done():
                start_task.cancel()
        if self._shutting_down or slot.close_requested or inst.state != "STARTING":
            inst.state = "CLOSING"
            await self._force_close(slot, inst)
            raise BrowserError("cancelled", "Browser was closed while starting.")
        inst.state = "READY"
        return inst

    def _settle_closed(self, slot: _Slot, inst: _Instance, *, timed_out: bool = False) -> bool:
        """Single quota-release decision based strictly on ``exit_confirmed``."""
        if inst.state == "STARTING":
            return False
        driver_warning = inst.driver.peek_state().cleanup_warning
        if not driver_warning and timed_out:
            driver_warning = "close_deadline_exceeded"
        if inst.driver.exit_confirmed:
            inst.state = "CLOSED"
            self._quota.discard(inst)
            self._sync_atexit()
            if slot.current is inst:
                slot.current = None
                slot.blocked_unclosed = False
                slot.cleanup_warning = driver_warning
            return True
        if slot.current is inst:
            self._quota.add(inst)
            self._sync_atexit()
            slot.blocked_unclosed = True
            base_msg = f"Unconfirmed browser exit (gen={inst.instance_gen}); quota retained."
            slot.cleanup_warning = f"{base_msg} ({driver_warning})" if driver_warning else base_msg
        logger.error("Failed to confirm browser exit for %s; retaining quota", inst.owner.key)
        return False

    async def _finalize_dead(self, slot: _Slot, inst: _Instance) -> None:
        inst.state = "CLOSING"
        await self._force_close(slot, inst)

    async def _force_close(
        self, slot: _Slot, inst: _Instance, *, timeout_s: float | None = None, deadline: float | None = None
    ) -> None:
        cancelled: asyncio.CancelledError | None = None
        if deadline is not None:
            close_deadline = deadline
        elif timeout_s is not None:
            close_deadline = time.monotonic() + max(0.05, timeout_s)
        else:
            close_deadline = time.monotonic() + max(0.05, self.config.close_timeout)
        rem = max(0.0, close_deadline - time.monotonic())
        timed_out = False
        try:
            if rem > 0:
                await asyncio.wait_for(inst.driver.close(deadline=close_deadline), timeout=rem)
            else:
                timed_out = True
        except asyncio.CancelledError as exc:
            cancelled = exc
            with contextlib.suppress(Exception):
                inst.driver.terminate_sync()
        except TimeoutError:
            timed_out = True
        except Exception:  # noqa: BLE001 — fall through to sync kill and confirmed-exit quota check
            with contextlib.suppress(Exception):
                inst.driver.terminate_sync()
        self._settle_closed(slot, inst, timed_out=timed_out)
        if cancelled is not None:
            raise cancelled

    async def close(
        self, key: OwnerKey, *, timeout_s: float | None = None, deadline: float | None = None
    ) -> tuple[bool, str]:
        slot = self._slots.get(key)
        if slot is None:
            return True, ""
        slot.close_requested = True
        if slot.start_task is not None and not slot.start_task.done():
            slot.start_task.cancel()
        if deadline is not None:
            close_deadline = deadline
        elif timeout_s is not None:
            close_deadline = time.monotonic() + max(0.05, timeout_s)
        else:
            close_deadline = time.monotonic() + max(0.05, self.config.close_timeout)
        slot.close_deadline = (
            close_deadline if slot.close_deadline is None else min(slot.close_deadline, close_deadline)
        )
        loop = asyncio.get_running_loop()
        while slot.busy:
            rem = close_deadline - time.monotonic()
            if rem <= 0:
                break
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout_at(loop.time() + rem):
                    await slot.done_event.wait()
        if slot.busy:
            return False, "close_pending_operation_in_flight"
        slot.busy = True
        slot.done_event.clear()
        try:
            inst = slot.current
            if inst is None:
                return not slot.blocked_unclosed, slot.cleanup_warning
            inst.state = "CLOSING"
            await self._force_close(slot, inst, deadline=slot.close_deadline or close_deadline)
            return not slot.blocked_unclosed, slot.cleanup_warning
        finally:
            if not self._shutting_down:
                slot.close_requested = False
            slot.close_deadline = None
            slot.busy = False
            slot.done_event.set()

    def terminate_all_sync(self) -> None:
        seen: set[_Instance] = set()
        for slot in list(self._slots.values()):
            inst = slot.current
            if inst is None:
                continue
            seen.add(inst)
            slot.close_requested = True
            with contextlib.suppress(Exception):
                inst.driver.terminate_sync()
            if inst.state == "STARTING":
                if slot.start_task is not None and not slot.start_task.done():
                    with contextlib.suppress(RuntimeError):
                        slot.start_task.cancel()
            else:
                self._settle_closed(slot, inst)
        for inst in list(self._quota):
            if inst not in seen:
                with contextlib.suppress(Exception):
                    inst.driver.terminate_sync()
        self._sync_atexit()
