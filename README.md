# iCode Browser-Use Plugin (`yun1091724578/browser-use`)

[![CI](https://github.com/yun1091724578/icode-browser-use/actions/workflows/ci.yml/badge.svg)](https://github.com/yun1091724578/icode-browser-use/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Runs short JavaScript inside a pure-Rust `boa_engine` (`=0.22.0`) helper isolated by a Windows L2 AppContainer + JobObject sandbox, speaking a strict length-bounded JSON-Line proxy protocol to a trusted Python CDP browser service over an isolated local Chrome/Edge instance.

## Quick Install via `icode plugin install`

On Windows 11 x64, review the Python package and native helper source before proceeding. Install the plugin directly from this Git repository (the manifest lives at repo root, so no `--subdir` is needed), build the native helper with Rust + MSVC, and bind its absolute path in PowerShell 7.3+:

```powershell
# 1. Inspect and install directly from the Git repository
icode plugin inspect https://github.com/yun1091724578/icode-browser-use.git
icode plugin install https://github.com/yun1091724578/icode-browser-use.git --scope workdir --select skill/browser

# 2. Build the standalone Windows native helper (requires Rust + MSVC toolchain)
git clone https://github.com/yun1091724578/icode-browser-use.git
cargo build --locked --release --manifest-path .\icode-browser-use\native\browser-js\Cargo.toml
$helper = (Resolve-Path .\icode-browser-use\native\browser-js\target\release\browser-js-helper.exe).Path

# 3. Bind helper path and attach the extension to Code
$inputRef = 'helper=' + (ConvertTo-Json -Compress -InputObject $helper)
icode plugin configure yun1091724578/browser-use --scope workdir --consumer Code --bind-input $inputRef --attach extensions=extension/browser
icode plugin show yun1091724578/browser-use --scope workdir
```

You can also validate, pack, or install from a clean local checkout (before running `cargo build`, or with `CARGO_TARGET_DIR` outside the checkout so `target/` build artifacts are not scanned):

```powershell
icode plugin validate .
icode plugin pack . --out ..\browser-use.icode-plugin.zip
icode plugin install . --scope workdir --select skill/browser
```

Reload iCode in this directory. Disable or uninstall cleanly at any time with `icode plugin disable yun1091724578/browser-use --scope workdir` or `icode plugin uninstall yun1091724578/browser-use --scope workdir`.

## Current Milestone Scope (v0.3.0)

- Exported tools: `browser_open`, `browser_query`, `browser_run`, `browser_close`
- Exported context: `browser_state` (read-only cache; never launches Chrome)
- Exported skill: `skill/browser`
- Runtime scope: `session` (`default_enabled: false`)
- Writes are **default-deny**: `ICODE_BROWSER_WRITE_ORIGINS` must explicitly list exact `scheme://host[:port]` origins.
- Same-owner concurrency is **fail-fast** (`unavailable` while another op or close is active; zero lock queuing).
- `queryFields` uses structured objects only: `{ css?, get: "text" | "value" | "checked" | "attr", attr? }` (legacy `::` string DSL rejected).
- Visibility delegates directly to Blink native `checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true })` as-is.
- Native helper hard caps: `max_calls <= 128`, `max_frame_bytes <= 256 KiB`, `op_timeout <= 120s`; `eval`/`Function` are disabled in the Boa engine.
- Support matrix & explicit non-goals: [SUPPORT_MATRIX.md](SUPPORT_MATRIX.md)
- User & contract guides: [docs/en/README.md](docs/en/README.md) · [docs/zh-Hans/README.md](docs/zh-Hans/README.md)

## Navigation & Network Boundary

- Enforced by driver: `validate_url` / `validate_url_async` plus CDP `Fetch.enable(resourceType="Document")` for driver navigations, HTTP `3xx` redirects, and same-session iframes. Downloads are denied fail-closed.
- Outside driver scope: subresources (`img`, `script`, `fetch`, `XHR`), multi-process OOPIFs, and synchronous pre-creation freezing of `target="_blank"` popups (not an L7 egress firewall).

## First Delivery Platform

- Windows 11 x64 (`sandbox_win32.py` L2 AppContainer + JobObject). Non-Windows platforms fail closed until equivalent OS kernel sandboxes are implemented.

## Build Native Helper

```sh
cargo build --locked --release --manifest-path native/browser-js/Cargo.toml
```

On Windows, pass the compiled `browser-js-helper.exe` via `--bind-input helper=<json-quoted-path>` when configuring `yun1091724578/browser-use`.
