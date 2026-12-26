# Browser Use（`yun1091724578/browser-use` v0.3.0）

在受 **Windows 11 x64 L2 AppContainer + JobObject** 沙箱隔离的纯 Rust `boa_engine`（`=0.22.0`）短寿命子进程中执行模型编写的短 JavaScript，通过限长 JSON-Line 协议调用可信 Python CDP 服务与本机隔离 Chrome。

## 工具与组件

- `browser_open(url, tab_id?)` — 按需启动隔离 Chrome 并导航（`requires_approval=True`）。
- `browser_query(tab_id, code)` — 执行只读 async JS（`<= 16 KiB`），写方法在代码结构上不可达。
- `browser_run(tab_id, code, purpose)` — 执行需审批的受控写 async JS（`<= 4 KiB`，单次最多 16 次写入，`requires_approval=True`）。`purpose` 仅用于审批展示，绝不进入确定性驱动层。
- `browser_close()` — 关闭当前所有者的临时浏览器，确认进程树退出后再释放配额，并在时限内尝试回收临时 Profile（超时或 OS 文件锁导致未完成时在 `cleanup_warning` 如实返回 `profile_cleanup_pending` 或 `close_pending_operation_in_flight`）。
- `browser_state` — 只读状态缓存上下文（绝不启动 Chrome）。
- `skill/browser` — 指导模型编写安全短 JS 的 5 条核心工作流规则。

## 安装与配置（免装 Rust / Visual Studio，默认关闭）

在 Windows 11 x64 上，插件已内置 `bin/win-amd64/browser-js-helper.exe`（仅依赖系统 DLL、免装 Rust / Visual Studio / VC++ 运行库，由 iCode 插件仓做 SHA-256 校验；运行时按 SHA-256 原子暂存到扩展可写的 `data_dir/bin` 再授予 AppContainer RX ACL，保持插件仓只读）。本机仍需安装 Chrome 或 Microsoft Edge（Windows 11 已预装 Edge）。

```powershell
icode plugin install https://github.com/yun1091724578/icode-browser-use.git --scope user --select skill/browser
icode plugin configure yun1091724578/browser-use --scope user --consumer Code --attach extensions=extension/browser
```

未安装 Git 时，可直接从 GitHub Release 压缩包安装：

```powershell
icode plugin install https://github.com/yun1091724578/icode-browser-use/releases/download/v0.3.0/icode-browser-use-v0.3.0.icode-plugin.zip --scope user --select skill/browser
icode plugin configure yun1091724578/browser-use --scope user --consumer Code --attach extensions=extension/browser
```

开发者可选覆盖：配置时传 `--bind-input helper=<json-quoted-exe-path>` 可用自编译的 `browser-js-helper.exe` 覆盖内置二进制。

可随时通过 `icode plugin disable yun1091724578/browser-use --scope user` 或 `icode plugin uninstall yun1091724578/browser-use --scope user` 停用或卸载。

## 明确契约边界

- **驱动强制执行**：URL/Origin 白名单与非公网 IP 拦截、严格默认拒写（`ICODE_BROWSER_WRITE_ORIGINS`）；CDP `Fetch.enable(resourceType="Document")` 覆盖顶层导航 / HTTP `3xx` 重定向 / 同会话 `iframe`；禁用自动下载；敏感字段/URL/Token 脱敏；Isolated World 执行与原型安全 `Element`/`Document` 访问；Boa 引擎级禁用 `eval`/`Function`（原生 helper 硬上限：`max_calls <= 128`、`max_frame_bytes <= 256 KiB`、`op_timeout <= 120s`）；**单向极简 fail-fast 生命周期**（同一所有者并发请求直接以 `unavailable` 拒绝，不做锁排队；`aclose()` 立即锁存停机态；仅在 `exit_confirmed` 后释放配额；外层 `CancelledError` 始终传播；启动超时映射 `BrowserError("timeout")`；附加途中已销毁的弹窗拒绝入表并尽力 detach）；**结构化 `queryFields`** 仅接受 `{ css?, get: "text"|"value"|"checked"|"attr", attr? }`（`css` 原样直传 Blink `querySelector`，拒绝旧 `::` 字符串 DSL）；**可见性按原样委托 Blink 原生 `checkVisibility({ visibilityProperty: true, contentVisibilityAuto: true })`**；基础单次写派发（`click`/`fill`/`selectValue`/仅限 `Tab|Shift+Tab|Escape` 的 `press`）如实记账 `not_sent` / `acknowledged` / `unknown`、任一拒写立即停写且零自动重放（按下态遇传输超时/取消会标记 `tainted` 并回收实例、不补发猜测性释放；遇 JS 弹窗打断则保留实例供 `tab.dialog()`/`tab.respondDialog()` 处理并提示输入状态不确定、建议事后 `browser_close()`）；截图上限 `8 MiB` PNG（存于 `.icode-browser-shots/`，不自动删除），落盘前按 `max_output_chars`（默认 `16,000`）预检回执预算；回执保持合法 JSON 并保留已记录的 `actions` 与 `screenshots`（默认预算下不超限；若外部配置过小的 `max_output_chars`，优先保合法 JSON 与完整动作/截图列表）；`browser_state` 仅保留最近 32 条 `unknown` 诊断记录（满额淘汰最旧条目，不会永久锁写）。
- **明确不在驱动范围内**：`queryFields` 旧 `::` 字符串 DSL；同所有者并发锁排队；`fill()` 的 HTML5 步长/范围/格式预检（受限 `<input>` 依赖 Blink 原生 setter 规范化并通过 `readback: "mismatched"` 暴露）；对抗性手势中改 DOM 防护、悬停/按下/keydown 后置复核、`preFocusValue` 回调篡改拦截、跨框架焦点/命名目标证明及动作指纹（`form*`/`href`/`commandfor`/`popovertarget`/`method="dialog"`）；手写 `display:contents`/`content-visibility`/`height:0`/`font-size:0`/CSS 裁剪模拟（`content-visibility:hidden` 宿主自身可能返回 `true`，仅后代返回 `false`）；Shadow DOM 穿透与 `<iframe>` 内部查询操作；负向等待（`gone`/`hidden`）；富文本编辑器、自定义掩码输入框、`selectValue()`/`waitFor()` 对 `inert`/模态 `<dialog>` 遮蔽校验；`press()` 中的 `Enter`/`Space`/编辑/字符键；直接点击 `<option>`/`<optgroup>`；子资源与多进程 OOPIF（非七层防火墙）；弹窗创建前同步冻结；文件上传、下载、Basic Auth、持久化登录态/Cookie/SSO、CAPTCHA/MFA 绕过；固定 `1280x900` 无头视口；非 Windows 平台。

完整边界矩阵见 [../../SUPPORT_MATRIX.md](../../SUPPORT_MATRIX.md)。
