# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""G5 end-to-end packaging & CLI lifecycle test (validate -> pack -> inspect -> install -> configure -> show -> disable -> enable -> uninstall)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

PLUGIN_ID = "yun1091724578/browser-use"
REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER_EXE = REPO_ROOT / "native" / "browser-js" / "target" / "release" / "browser-js-helper.exe"
_IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "_icode_host",
    "target",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "*.pyc",
    "*.whl",
    "*.icode-plugin.zip",
)


def _run_icode(args: list[str], *, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from chrys.app.cli.app import main; raise SystemExit(main())", *args],
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120.0,
        check=False,
    )


def _apply_plan(args: list[str], *, env: dict[str, str], cwd: Path) -> dict[str, Any]:
    preview = _run_icode([*args, "--json"], env=env, cwd=cwd)
    assert preview.returncode in (0, 2), (
        f"preview failed ({preview.returncode}): {args}\n{preview.stdout}\n{preview.stderr}"
    )
    data = json.loads(preview.stdout)
    if data.get("status") != "confirmation_required":
        return data
    digest = str((data.get("plan") or {}).get("plan_digest") or "")
    assert digest, f"Missing plan_digest: {data}"
    applied = _run_icode([*args, "--confirm", digest, "--json"], env=env, cwd=cwd)
    assert applied.returncode == 0, f"apply failed ({applied.returncode}): {args}\n{applied.stdout}\n{applied.stderr}"
    return json.loads(applied.stdout)


def test_g5_validate_pack_inspect_install_disable_enable_uninstall() -> None:
    if importlib.util.find_spec("chrys") is None:
        pytest.skip("iCode host package (chrys) is not installed in this Python environment.")
    env = dict(os.environ)
    workdir = Path(tempfile.mkdtemp(prefix="icode-g5-pack-")).resolve()
    clean_pkg = workdir / "clean_pkg"
    zip_path = workdir / "browser-use.icode-plugin.zip"
    try:
        user_before = _run_icode(["plugin", "list", "--scope", "user", "--json"], env=env, cwd=workdir)
        assert user_before.returncode == 0
        had_user_plugin = any(p.get("plugin_id") == PLUGIN_ID for p in json.loads(user_before.stdout)["plugins"])

        shutil.copytree(REPO_ROOT, clean_pkg, ignore=_IGNORE)
        val = _run_icode(["plugin", "validate", str(clean_pkg)], env=env, cwd=workdir)
        assert val.returncode == 0 and f"VALID {PLUGIN_ID}@0.3.0" in val.stdout

        packed = _run_icode(["plugin", "pack", str(clean_pkg), "-o", str(zip_path), "--json"], env=env, cwd=workdir)
        assert packed.returncode == 0, f"{packed.stdout}\n{packed.stderr}"
        assert zip_path.is_file()

        inspected = _run_icode(["plugin", "inspect", str(zip_path), "--json"], env=env, cwd=workdir)
        assert inspected.returncode == 0, f"{inspected.stdout}\n{inspected.stderr}"
        meta = json.loads(inspected.stdout)
        assert "0.3.0" in json.dumps(meta)
        comps = {c["id"]: c for c in meta["manifest"]["components"]}
        assert comps["skill/browser"]["supported"] is True
        assert comps["extension/browser"]["supported"] is (sys.platform == "win32")

        _apply_plan(
            ["plugin", "install", str(zip_path), "--scope", "workdir", "-C", str(workdir), "--select", "skill/browser"],
            env=env,
            cwd=workdir,
        )
        if sys.platform == "win32":
            # Zero-config attach: bundled exec/helper resolves without --bind-input.
            _apply_plan(
                [
                    "plugin",
                    "configure",
                    PLUGIN_ID,
                    "--scope",
                    "workdir",
                    "-C",
                    str(workdir),
                    "--consumer",
                    "Code",
                    "--attach",
                    "extensions=extension/browser",
                ],
                env=env,
                cwd=workdir,
            )

            # Optional developer override (--bind-input helper=...) and --unset-input still work.
            helper_path = HELPER_EXE.resolve()
            if not helper_path.is_file():
                helper_path = workdir / "placeholder-helper.exe"
                helper_path.write_bytes(b"placeholder")
            helper_json = json.dumps(str(helper_path))
            _apply_plan(
                [
                    "plugin",
                    "configure",
                    PLUGIN_ID,
                    "--scope",
                    "workdir",
                    "-C",
                    str(workdir),
                    "--bind-input",
                    f"helper={helper_json}",
                ],
                env=env,
                cwd=workdir,
            )
            _apply_plan(
                [
                    "plugin",
                    "configure",
                    PLUGIN_ID,
                    "--scope",
                    "workdir",
                    "-C",
                    str(workdir),
                    "--unset-input",
                    "helper",
                ],
                env=env,
                cwd=workdir,
            )

        show = _run_icode(
            ["plugin", "show", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir), "--json"],
            env=env,
            cwd=workdir,
        )
        assert show.returncode == 0 and PLUGIN_ID in show.stdout

        # Self-contained rollback lifecycle using a mutable origin directory:
        # install(v0.2.9) -> configure (no --bind-input) -> swap origin to v0.3.0 -> update -> rollback -> update.
        origin_dir = workdir / "origin_bundle"
        shutil.copytree(clean_pkg, origin_dir)
        manifest_path = origin_dir / "icode.plugin.yaml"
        orig_manifest_text = manifest_path.read_text(encoding="utf-8")
        manifest_path.write_text(orig_manifest_text.replace("version: 0.3.0", "version: 0.2.9", 1), encoding="utf-8")

        _apply_plan(
            ["plugin", "uninstall", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)],
            env=env,
            cwd=workdir,
        )
        _apply_plan(
            [
                "plugin",
                "install",
                str(origin_dir),
                "--scope",
                "workdir",
                "-C",
                str(workdir),
                "--select",
                "skill/browser",
            ],
            env=env,
            cwd=workdir,
        )
        if sys.platform == "win32":
            _apply_plan(
                [
                    "plugin",
                    "configure",
                    PLUGIN_ID,
                    "--scope",
                    "workdir",
                    "-C",
                    str(workdir),
                    "--consumer",
                    "Code",
                    "--attach",
                    "extensions=extension/browser",
                ],
                env=env,
                cwd=workdir,
            )
        show_029 = _run_icode(
            ["plugin", "show", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir), "--json"],
            env=env,
            cwd=workdir,
        )
        assert show_029.returncode == 0 and "0.2.9" in show_029.stdout

        manifest_path.write_text(orig_manifest_text, encoding="utf-8")
        _apply_plan(["plugin", "update", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)
        show_030 = _run_icode(
            ["plugin", "show", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir), "--json"],
            env=env,
            cwd=workdir,
        )
        assert show_030.returncode == 0 and "0.3.0" in show_030.stdout

        _apply_plan(["plugin", "rollback", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)
        rb_show = _run_icode(
            ["plugin", "show", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir), "--json"],
            env=env,
            cwd=workdir,
        )
        assert rb_show.returncode == 0 and "0.2.9" in rb_show.stdout

        _apply_plan(["plugin", "update", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)
        show_final = _run_icode(
            ["plugin", "show", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir), "--json"],
            env=env,
            cwd=workdir,
        )
        assert show_final.returncode == 0 and "0.3.0" in show_final.stdout

        _apply_plan(["plugin", "disable", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)
        _apply_plan(["plugin", "enable", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)
        _apply_plan(["plugin", "uninstall", PLUGIN_ID, "--scope", "workdir", "-C", str(workdir)], env=env, cwd=workdir)

        user_list = _run_icode(["plugin", "list", "--scope", "user", "--json"], env=env, cwd=workdir)
        assert user_list.returncode == 0
        has_user_plugin_after = any(p.get("plugin_id") == PLUGIN_ID for p in json.loads(user_list.stdout)["plugins"])
        assert has_user_plugin_after == had_user_plugin
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
