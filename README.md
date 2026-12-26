# iCode Browser-Use Plugin (`yun1091724578/browser-use`)

[![CI](https://github.com/yun1091724578/icode-browser-use/actions/workflows/ci.yml/badge.svg)](https://github.com/yun1091724578/icode-browser-use/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

Runs short JavaScript inside a pure-Rust `boa_engine` (`=0.22.0`) helper isolated by a Windows L2 AppContainer + JobObject sandbox, speaking a strict length-bounded JSON-Line proxy protocol to a trusted Python CDP browser service over an isolated local Chrome/Edge instance.

## Quick Install (Zero Rust / Zero Visual Studio Required)

On **Windows 11 x64**, the native helper (`bin/win-amd64/browser-js-helper.exe`, statically linked / OS-DLL-only with zero Visual C++ Redistributable, Rust, or Visual Studio requirement) is bundled inside the plugin package and SHA-256 verified by iCode's plugin store. At runtime, it is staged atomically by SHA-256 into the extension's writable `data_dir/bin` before AppContainer RX ACL setup so the plugin store stays read-only. You only need a local Chrome or Microsoft Edge installation (Edge is preinstalled on Windows 11).

Install and attach to `Code` in **2 commands** (PowerShell):

```powershell
# 1. Inspect / install directly from GitHub (use --scope workdir instead of --scope user for project-only install)
icode plugin install https://github.com/yun1091724578/icode-browser-use.git --scope user --select skill/browser

# 2. Attach to Code (no --bind-input needed; uses the bundled SHA-256-verified helper automatically)
icode plugin configure yun1091724578/browser-use --scope user --consumer Code --attach extensions=extension/browser
```

> **No Git installed?** Install directly from the GitHub Release `.icode-plugin.zip` instead:
> ```powershell
> icode plugin install https://github.com/yun1091724578/icode-browser-use/releases/download/v0.3.0/icode-browser-use-v0.3.0.icode-plugin.zip --scope user --select skill/browser
> icode plugin configure yun1091724578/browser-use --scope user --consumer Code --attach extensions=extension/browser
> ```

Reload iCode (or run `/reload`). Disable or uninstall cleanly at any time with `icode plugin disable yun1091724578/browser-use --scope user` or `icode plugin uninstall yun1091724578/browser-use --scope user`.

### Optional: Override with a Self-Built Native Helper (Developers)

If you want to build `browser-js-helper.exe` from Rust source yourself (requires Rust + MSVC or GNU toolchain) and override the bundled binary:

```powershell
git clone https://github.com/yun1091724578/icode-browser-use.git
cargo build --locked --release --manifest-path .\icode-browser-use\native\browser-js\Cargo.toml
$helper = (Resolve-Path .\icode-browser-use\native\browser-js\target\release\browser-js-helper.exe).Path
$inputRef = 'helper=' + (ConvertTo-Json -Compress -InputObject $helper)
icode plugin configure yun1091724578/browser-use --scope user --consumer Code --bind-input $inputRef --attach extensions=extension/browser
```

You can also validate, pack, or install from a clean local checkout (before running `cargo build`, or with `CARGO_TARGET_DIR` outside the checkout so `target/` build artifacts are not scanned):

```powershell
icode plugin validate .
icode plugin pack . --out ..\browser-use.icode-plugin.zip
icode plugin install . --scope workdir --select skill/browser
```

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

## Build Native Helper (Optional)

```sh
cargo build --locked --release --manifest-path native/browser-js/Cargo.toml
```

On Windows, end users automatically use the bundled `bin/win-amd64/browser-js-helper.exe`. Developers testing a custom build can override it via `--bind-input helper=<json-quoted-path>` when configuring `yun1091724578/browser-use`.
