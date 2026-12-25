# Browser Use (`yun1091724578/browser-use` v0.3.0)

Run short JavaScript inside a sandboxed pure-Rust `boa_engine` (`=0.22.0`) helper isolated by Windows 11 x64 L2 AppContainer + JobObject, talking over a strict length-bounded JSON-Line proxy protocol to a trusted Python CDP browser service over an isolated local Chrome instance.

## Tools & Components

- `browser_open(url, tab_id?)` — launches isolated Chrome on demand and navigates (`requires_approval=True`).
- `browser_query(tab_id, code)` — executes read-only async JS (`<= 16 KiB`); write methods are statically unreachable.
- `browser_run(tab_id, code, purpose)` — executes approved write async JS (`<= 4 KiB`, max 16 writes, `requires_approval=True`). `purpose` is displayed on the approval card only and is never passed into the deterministic driver.
- `browser_close()` — closes the owner's browser, confirms process-tree exit before releasing quota, and attempts bounded temp profile deletion (surfacing `profile_cleanup_pending` or `close_pending_operation_in_flight` in `cleanup_warning`).
- `browser_state` — read-only cache context (never launches Chrome).
- `skill/browser` — workflow guidance for model-written JS.

## Install & Configure (Default Disabled)

```powershell
icode plugin install https://github.com/yun1091724578/icode-browser-use.git --scope workdir --select skill/browser
git clone https://github.com/yun1091724578/icode-browser-use.git
cargo build --locked --release --manifest-path .\icode-browser-use\native\browser-js\Cargo.toml
$helper = (Resolve-Path .\icode-browser-use\native\browser-js\target\release\browser-js-helper.exe).Path
$inputRef = 'helper=' + (ConvertTo-Json -Compress -InputObject $helper)
icode plugin configure yun1091724578/browser-use --scope workdir --consumer Code --bind-input $inputRef --attach extensions=extension/browser
```

Disable or uninstall cleanly at any time with `icode plugin disable yun1091724578/browser-use --scope workdir` or `icode plugin uninstall yun1091724578/browser-use --scope workdir`.

## Explicit Contract Boundaries

- **Enforced by driver**: URL/origin allowlist + non-global IP denial + strict default-deny write origins (`ICODE_BROWSER_WRITE_ORIGINS`); CDP `Fetch.enable(resourceType="Document")` for driver navigations, `3xx` redirects, and same-session iframes; download denial; sensitive field/URL/token redaction; Isolated World execution with prototype-safe `Element`/`Document` access; engine-level lock disabling `eval`/`Function` inside the Boa helper (native hard caps: `max_calls <= 128`, `max_frame_bytes <= 256 KiB`, `op_timeout <= 120s`); single-direction fail-fast lifecycle (concurrent calls on the same owner fail fast with `unavailable` — zero lock queuing; `aclose()` latches shutdown immediately; quota released strictly on `exit_confirmed`; caller `CancelledError` preserved; startup timeouts map to `BrowserError("timeout")`; popups destroyed mid-attach are rejected and detached cleanly); structured `queryFields` descriptors `{ css?, get: "text"|"value"|"checked"|"attr", attr? }` (passing `css` verbatim to Blink `querySelector` and rejecting legacy `::` strings); Blink native `checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true })` used as-is for `snapshot()` and `waitFor()`; basic single-shot write dispatch (`click`/`fill`/`selectValue`/`Tab|Shift+Tab|Escape` `press`) recording honest `not_sent` / `acknowledged` / `unknown`, halting subsequent writes on any rejection, and never auto-replaying (transport/cancel interruption of a pressed input taints and recycles the instance without speculative release; JS dialog interruption leaves the instance alive for `tab.dialog()`/`tab.respondDialog()` with uncertain input state, recommending `browser_close()` afterwards); `8 MiB` PNG screenshots in `.icode-browser-shots/` (no auto-pruning) with pre-write `max_output_chars` (`16,000` default) receipt-budget checking; valid JSON receipts preserving recorded `actions` and `screenshots` (kept within budget under default limits; undersized custom `max_output_chars` prioritizes validity and action/screenshot preservation); bounded 32-entry diagnostic ring of recent `unknown` actions in `browser_state` (never locks writes permanently).
- **Explicitly out of scope**: Legacy `::` DSL in `queryFields`; concurrent per-owner queuing; HTML5 constraint/step/range/format pre-validation in `fill()` (constrained `<input>` types rely on Blink native setter normalization and report `readback: "mismatched"`); adversarial mid-gesture DOM rewriting defenses, hover/press/keydown target re-verification, `preFocusValue` guards, cross-frame focus/named-target proofs, or action fingerprinting (`form*`/`href`/`commandfor`/`popovertarget`/`method="dialog"`); custom `display:contents`/`content-visibility`/`height:0`/`font-size:0`/CSS clipping heuristics (`content-visibility:hidden` hosts themselves may return `true` while descendants return `false`); Shadow DOM piercing and `<iframe>` interiors; negative waits (`gone`/`hidden`); rich-text editors, custom masked inputs, `inert`/modal `<dialog>` occlusion checks; `Enter`/`Space`/editing/character keys in `press()`; direct `<option>`/`<optgroup>` clicks; subresources/OOPIFs (not an L7 firewall); synchronous pre-creation freezing of popups; uploads, downloads, Basic Auth, persistent cookies/SSO, CAPTCHA/MFA bypass; fixed `1280x900` headless viewport; non-Windows platforms.

See [../../SUPPORT_MATRIX.md](../../SUPPORT_MATRIX.md) for the full boundary matrix.
