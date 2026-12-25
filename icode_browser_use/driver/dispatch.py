# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Single-owner native input dispatcher for Browser Use v0.3.

This module is the ONLY file in the repository permitted to emit
``Input.dispatchMouseEvent`` (enforced by ``tests/test_v3_architecture_gates.py``).
Performs basic pre-dispatch checks, sends each gesture exactly once, never auto-replays,
and records honest ``not_sent`` / ``acknowledged`` / ``unknown`` facts (including when a
JS dialog or transport error interrupts a pressed input).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import Any

from ..cdp import CDPClient, CDPConnectionClosed, CDPTimeout
from ..protocol import ActionRecord, BrowserError
from .dom_actions import WriteDispatchError, call_async_or_not_sent, call_sync_or_not_sent, classify_press_key
from .tabs import TabRecord

__all__ = ["InputDispatcher", "WriteDispatchError"]


async def _await_or_dialog(
    coro: Any,
    dialog_event: asyncio.Event,
    *,
    timeout: float,
) -> tuple[bool, Any]:
    cmd_task = asyncio.create_task(coro)
    dlg_task = asyncio.create_task(dialog_event.wait())
    try:
        done, pending = await asyncio.wait(
            {cmd_task, dlg_task},
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if cmd_task in done:
            return False, cmd_task.result()
        if dlg_task in done and dialog_event.is_set():
            return True, None
        raise CDPTimeout("input_dispatch", timeout)
    except asyncio.CancelledError:
        for task in (cmd_task, dlg_task):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
        raise


class InputDispatcher:
    """Sole owner of mouse and keyboard CDP dispatch (single-shot, zero auto-replay)."""

    def __init__(self) -> None:
        self._tainted = False

    @property
    def tainted(self) -> bool:
        return self._tainted

    async def release_if_pressed(self, client: CDPClient | None) -> bool:
        del client
        return False

    async def click(
        self,
        client: CDPClient,
        tab: TabRecord,
        *,
        runtime_source: str,
        runtime_sha256: str,
        run_id: str,
        doc_epoch: int,
        handle: int,
        seq: int,
        timeout_s: float = 8.0,
        on_unknown: Callable[[ActionRecord], None] | None = None,
    ) -> tuple[ActionRecord, dict[str, Any]]:
        if not run_id or seq <= 0:
            raise WriteDispatchError(
                ActionRecord(seq, "node.click", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="missing_identity"),
                "protocol_error",
                "node.click requires non-empty run_id and seq > 0.",
                halt_writes=True,
            )
        if tab.pending_dialog is not None:
            raise WriteDispatchError(
                ActionRecord(seq, "node.click", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="dialog_open"),
                "dialog_open",
                "A JavaScript dialog is open; respond or inspect before clicking.",
            )
        prep = await call_sync_or_not_sent(
            client,
            tab,
            runtime_source=runtime_source,
            runtime_sha256=runtime_sha256,
            run_id=run_id,
            doc_epoch=doc_epoch,
            op="prepareClick",
            payload={"handle": handle},
            seq=seq,
            action_op="node.click",
            halt_on_unavailable=True,
        )
        val = prep.get("value")
        if not isinstance(val, dict):
            raise WriteDispatchError(
                ActionRecord(seq, "node.click", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="prepareClick"),
                "protocol_error",
                "prepareClick did not return coordinates.",
                halt_writes=True,
            )
        x, y = float(val["x"]), float(val["y"])

        try:
            await client.send(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": x, "y": y, "button": "none"},
                session_id=tab.session_id,
                timeout=min(3.0, timeout_s),
            )
        except BrowserError as exc:
            raise WriteDispatchError(
                ActionRecord(seq, "node.click", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="mouseMoved"),
                exc.code,
                exc.message,
                halt_writes=True,
            ) from exc

        release_params: dict[str, Any] = {
            "type": "mouseReleased",
            "x": x,
            "y": y,
            "button": "left",
            "clickCount": 1,
        }
        sent = False
        release_attempted = False

        def _unk(phase: str, reason: str) -> ActionRecord:
            return ActionRecord(
                seq, "node.click", "unknown", run_id=run_id, tab_id=tab.tab_id, phase=phase, reason=reason
            )

        def _mark_pressed() -> None:
            nonlocal sent
            sent = True

        def _mark_release_attempted() -> None:
            nonlocal release_attempted
            release_attempted = True

        tab.dialog_event.clear()
        try:
            dlg_opened, _ = await _await_or_dialog(
                client.send(
                    "Input.dispatchMouseEvent",
                    {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1},
                    session_id=tab.session_id,
                    timeout=min(4.0, timeout_s),
                    on_before_wire=_mark_pressed,
                ),
                tab.dialog_event,
                timeout=min(4.0, timeout_s),
            )
            if dlg_opened:
                rec = _unk("mousePressed", "dialog_interrupted_down")
                if on_unknown is not None:
                    on_unknown(rec)
                raise WriteDispatchError(
                    rec,
                    "dialog_open",
                    "Dialog opened during mousePressed before release; browser input state is uncertain "
                    "(no speculative release sent). Inspect/handle the dialog via tab.dialog()/tab.respondDialog(), "
                    "then call browser_close() before further clicks.",
                    halt_writes=True,
                )

            dlg_opened_rel, _ = await _await_or_dialog(
                client.send(
                    "Input.dispatchMouseEvent",
                    release_params,
                    session_id=tab.session_id,
                    timeout=min(4.0, timeout_s),
                    on_before_wire=_mark_release_attempted,
                ),
                tab.dialog_event,
                timeout=min(4.0, timeout_s),
            )
            return (
                ActionRecord(seq, "node.click", "acknowledged", run_id=run_id, tab_id=tab.tab_id, phase="completed"),
                {"clicked": True, "dialogOpened": dlg_opened_rel or tab.pending_dialog is not None},
            )
        except asyncio.CancelledError:
            if sent:
                self._tainted = True
                if on_unknown is not None:
                    on_unknown(_unk("mouseReleased" if release_attempted else "mousePressed", "cancelled"))
            raise
        except WriteDispatchError:
            raise
        except (CDPTimeout, CDPConnectionClosed, BrowserError) as exc:
            if sent:
                self._tainted = True
                rec = _unk("mouseReleased" if release_attempted else "mousePressed", exc.code)
                if on_unknown is not None:
                    on_unknown(rec)
                raise WriteDispatchError(
                    rec, exc.code, f"Click outcome unknown after send: {exc}", halt_writes=True
                ) from exc
            raise WriteDispatchError(
                ActionRecord(seq, "node.click", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="before_wire"),
                exc.code,
                exc.message,
            ) from exc

    async def press(
        self,
        client: CDPClient,
        tab: TabRecord,
        *,
        runtime_source: str,
        runtime_sha256: str,
        run_id: str,
        doc_epoch: int,
        handle: int,
        key: str,
        seq: int,
        timeout_s: float = 5.0,
        on_unknown: Callable[[ActionRecord], None] | None = None,
    ) -> tuple[ActionRecord, dict[str, Any]]:
        if not run_id or seq <= 0:
            raise WriteDispatchError(
                ActionRecord(seq, "node.press", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="missing_identity"),
                "protocol_error",
                "node.press requires non-empty run_id and seq > 0.",
                halt_writes=True,
            )
        if tab.pending_dialog is not None:
            raise WriteDispatchError(
                ActionRecord(seq, "node.press", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="dialog_open"),
                "dialog_open",
                "A JavaScript dialog is open; respond before pressing keys.",
            )
        norm_key, err_code, err_msg = classify_press_key(key)
        if norm_key is None:
            raise WriteDispatchError(
                ActionRecord(seq, "node.press", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="key_rejected"),
                err_code,
                err_msg,
                halt_writes=True,
            )
        canonical_key, down_params, up_params = norm_key
        await call_async_or_not_sent(
            client,
            tab,
            runtime_source=runtime_source,
            runtime_sha256=runtime_sha256,
            run_id=run_id,
            doc_epoch=doc_epoch,
            op="prepareFocus",
            payload={"handle": handle, "key": canonical_key},
            seq=seq,
            action_op="node.press",
            halt_on_unavailable=True,
        )

        sent = False
        release_attempted = False

        def _unk(phase: str, reason: str) -> ActionRecord:
            return ActionRecord(
                seq, "node.press", "unknown", run_id=run_id, tab_id=tab.tab_id, phase=phase, reason=reason
            )

        def _mark_down() -> None:
            nonlocal sent
            sent = True

        def _mark_up_attempted() -> None:
            nonlocal release_attempted
            release_attempted = True

        tab.dialog_event.clear()
        try:
            dlg_opened, _ = await _await_or_dialog(
                client.send(
                    "Input.dispatchKeyEvent",
                    down_params,
                    session_id=tab.session_id,
                    timeout=min(3.0, timeout_s),
                    on_before_wire=_mark_down,
                ),
                tab.dialog_event,
                timeout=min(3.0, timeout_s),
            )
            if dlg_opened:
                rec = _unk("keyDown", "dialog_interrupted_down")
                if on_unknown is not None:
                    on_unknown(rec)
                raise WriteDispatchError(
                    rec,
                    "dialog_open",
                    "Dialog opened during keyDown before keyUp; browser input state is uncertain "
                    "(no speculative release sent). Inspect/handle the dialog via tab.dialog()/tab.respondDialog(), "
                    "then call browser_close() before further input.",
                    halt_writes=True,
                )

            dlg_opened_up, _ = await _await_or_dialog(
                client.send(
                    "Input.dispatchKeyEvent",
                    up_params,
                    session_id=tab.session_id,
                    timeout=min(3.0, timeout_s),
                    on_before_wire=_mark_up_attempted,
                ),
                tab.dialog_event,
                timeout=min(3.0, timeout_s),
            )
            return (
                ActionRecord(seq, "node.press", "acknowledged", run_id=run_id, tab_id=tab.tab_id, phase="completed"),
                {"pressed": key, "dialogOpened": dlg_opened_up or tab.pending_dialog is not None},
            )
        except asyncio.CancelledError:
            if sent:
                self._tainted = True
                if on_unknown is not None:
                    on_unknown(_unk("keyUp" if release_attempted else "keyDown", "cancelled"))
            raise
        except WriteDispatchError:
            raise
        except (CDPTimeout, CDPConnectionClosed, BrowserError) as exc:
            if sent:
                self._tainted = True
                rec = _unk("keyUp" if release_attempted else "keyDown", exc.code)
                if on_unknown is not None:
                    on_unknown(rec)
                raise WriteDispatchError(
                    rec, exc.code, f"Key press outcome unknown after send: {exc}", halt_writes=True
                ) from exc
            raise WriteDispatchError(
                ActionRecord(seq, "node.press", "not_sent", run_id=run_id, tab_id=tab.tab_id, phase="before_wire"),
                exc.code,
                exc.message,
            ) from exc
