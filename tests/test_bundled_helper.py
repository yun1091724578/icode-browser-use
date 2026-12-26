# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Tests for bundled exec/helper resolution, SHA-256 staging, and AppContainer execution."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
from chrys.extensions import SessionRuntimeContext, ToolContext

from icode_browser_use import adapter
from icode_browser_use.policy import BrowserConfig, validate_helper_binary
from icode_browser_use.protocol import BrowserError

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_HELPER = REPO_ROOT / "bin" / "win-amd64" / "browser-js-helper.exe"
WIN32_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="Windows L2 AppContainer test requires win32")


def _session_ctx(
    cwd: Path,
    *,
    data_dir: Path,
    inputs: dict[str, str] | None = None,
    resources: dict[str, Path] | None = None,
) -> SessionRuntimeContext:
    return SessionRuntimeContext(
        settings={},
        inputs=inputs or {},
        data_format="1",
        cwd=cwd,
        workspace_dirs=(cwd,),
        _data_dir=lambda: data_dir,
        _session_data_dir=lambda: None,
        _resources=resources or {},
    )


@pytest.mark.asyncio
async def test_bundled_helper_stages_by_sha256_reuses_rotates_and_preserves_source(tmp_path: Path) -> None:
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    bundled = store_dir / "browser-js-helper.exe"
    payload_v1 = b"MZ-bundled-helper-v1"
    bundled.write_bytes(payload_v1)
    mtime_v1 = bundled.stat().st_mtime_ns
    sha_v1 = hashlib.sha256(payload_v1).hexdigest().lower()

    data_dir = tmp_path / "data"
    sctx = _session_ctx(tmp_path, data_dir=data_dir, resources={"helper": bundled})
    rt = await adapter.browser_runtime(sctx)
    staged_v1 = Path(rt.registry.config.helper_path)
    assert staged_v1 == data_dir / "bin" / f"browser-js-helper-{sha_v1[:16]}.exe"
    assert staged_v1.read_bytes() == payload_v1
    assert bundled.read_bytes() == payload_v1
    assert bundled.stat().st_mtime_ns == mtime_v1

    # ToolContext resolution reuses the exact same staged copy.
    tctx = ToolContext.for_testing(
        tmp_path,
        data_dir=data_dir,
        session_id="s-bundle",
        binding_id="b-1",
        invocation_type="turn",
        invocation_id="i-1",
        resources={"helper": bundled},
        runtime=rt,
    )
    owner = adapter._resolve_owner(tctx, rt.registry)
    assert Path(owner.helper_path) == staged_v1

    # Updating bundled bytes stages a new digest and cleans up the old staged copy.
    payload_v2 = b"MZ-bundled-helper-v2-updated"
    bundled.write_bytes(payload_v2)
    sha_v2 = hashlib.sha256(payload_v2).hexdigest().lower()
    rt2 = await adapter.browser_runtime(sctx)
    staged_v2 = Path(rt2.registry.config.helper_path)
    assert staged_v2 == data_dir / "bin" / f"browser-js-helper-{sha_v2[:16]}.exe"
    assert staged_v2.read_bytes() == payload_v2
    assert not staged_v1.exists()

    # Closing never requires helper staging even if data_dir is unusable.
    close_ctx = ToolContext.for_testing(
        tmp_path,
        data_dir=tmp_path / "nonexistent-file-dir",
        session_id="s-bundle",
        binding_id="b-1",
        invocation_type="turn",
        invocation_id="i-1",
        resources={"helper": bundled},
        runtime=rt2,
    )
    closing_owner = adapter._resolve_owner(close_ctx, rt2.registry, allow_when_closing=True)
    assert closing_owner.session_id == "s-bundle"


@pytest.mark.asyncio
async def test_explicit_input_overrides_bundled_and_missing_fails_closed(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled.exe"
    bundled.write_bytes(b"bundled")
    override = tmp_path / "override.exe"
    override.write_bytes(b"override")
    data_dir = tmp_path / "data"

    tctx_override = ToolContext.for_testing(
        tmp_path,
        data_dir=data_dir,
        session_id="s-ov",
        binding_id="b-1",
        invocation_type="turn",
        invocation_id="i-1",
        inputs={"helper": str(override)},
        resources={"helper": bundled},
    )
    resolved = adapter._resolve_helper_path(tctx_override)
    assert resolved == str(override)
    assert not (data_dir / "bin").exists()

    tctx_missing = ToolContext.for_testing(
        tmp_path,
        data_dir=data_dir,
        session_id="s-miss",
        binding_id="b-1",
        invocation_type="turn",
        invocation_id="i-1",
    )
    missing_path = adapter._resolve_helper_path(tctx_missing, fallback=BrowserConfig().helper_path)
    with pytest.raises(BrowserError) as err:
        validate_helper_binary(missing_path)
    assert err.value.code == "unavailable"


@WIN32_ONLY
@pytest.mark.asyncio
async def test_staged_real_helper_runs_in_appcontainer_without_mutating_source(tmp_path: Path) -> None:
    import ctypes
    from ctypes import wintypes

    from chrys.foundation.platform.files import create_owner_only_directory

    from icode_browser_use.sandbox_win32 import spawn_sandboxed

    assert BUNDLED_HELPER.is_file(), f"Missing bundled helper: {BUNDLED_HELPER}"
    store_dir = tmp_path / "store"
    store_dir.mkdir()
    source_copy = store_dir / "browser-js-helper.exe"
    source_bytes = BUNDLED_HELPER.read_bytes()
    source_copy.write_bytes(source_bytes)
    source_mtime = source_copy.stat().st_mtime_ns

    def _sddl(path: Path) -> str:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        sd_ptr = wintypes.LPVOID()
        rc = advapi32.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None, ctypes.byref(sd_ptr))
        assert rc == 0, f"GetNamedSecurityInfoW failed: {rc}"
        try:
            str_ptr = wintypes.LPWSTR()
            ok = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                sd_ptr, 1, 4, ctypes.byref(str_ptr), None
            )
            assert ok, f"ConvertSecurityDescriptorToStringSecurityDescriptorW failed: {ctypes.get_last_error()}"
            try:
                return str(str_ptr.value or "")
            finally:
                kernel32.LocalFree(str_ptr)
        finally:
            kernel32.LocalFree(sd_ptr)

    sddl_before = _sddl(source_copy)
    data_dir = tmp_path / "owner_only_data"
    create_owner_only_directory(data_dir, parents=True, exist_ok=True)

    sctx = _session_ctx(tmp_path, data_dir=data_dir, resources={"helper": source_copy})
    rt = await adapter.browser_runtime(sctx)
    staged = Path(rt.registry.config.helper_path)
    assert staged.is_file() and staged != source_copy
    assert staged.is_relative_to(data_dir / "bin")

    proc = spawn_sandboxed(staged, memory_limit_bytes=128 * 1024 * 1024, active_process_limit=1)
    try:
        proc.write_stdin((json.dumps({"v": 1, "op": "hello"}) + "\n").encode("utf-8"))
        out, _ = proc.read_stdout_bounded(timeout_s=5.0)
        hello = json.loads(out.decode("utf-8").splitlines()[0])
        assert hello["op"] == "hello" and hello["engine"] == "boa" and hello["version"] == "0.22.0"

        run_frame = {"v": 1, "op": "run", "run": "r1", "code": "return 40 + 2;", "timeout_ms": 5000, "readonly": True}
        proc.write_stdin((json.dumps(run_frame) + "\n").encode("utf-8"))
        out2, _ = proc.read_stdout_bounded(timeout_s=5.0)
        done = json.loads(out2.decode("utf-8").splitlines()[0])
        assert done["op"] == "done" and done["value"] == 42
        assert proc.wait_exit(timeout_s=5.0) == 0
    finally:
        await proc.akill_and_cleanup(timeout_s=2.0)

    # Source inside simulated PluginStore stays completely untouched (bytes, mtime, DACL).
    assert source_copy.read_bytes() == source_bytes
    assert source_copy.stat().st_mtime_ns == source_mtime
    assert _sddl(source_copy) == sddl_before
