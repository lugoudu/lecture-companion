# 原生界面实施报告（第一里程碑 + C 阶段前半）

日期：2026-10-21。范围：`native/`（SwiftUI/AppKit 外壳）、`static/reading/`（阅读页）、
`scripts/build_native.sh`。未修改 `companion.py` / `native_backend.py` / `learning.py` 与后端测试。

## 一、变更文件

| 文件 | 说明 |
|---|---|
| `native/Package.swift` | SwiftPM 包，`.macOS(.v26)`，Swift 6 语言模式 |
| `native/Sources/.../LectureCompanionApp.swift` | `@main`、WindowGroup、Settings scene、AppDelegate（退出收尾） |
| `ContentView.swift` | `NavigationSplitView` 侧边栏 + 详情、工具栏、状态胶囊、日志面板 |
| `ReadingWebView.swift` | WKWebView 封装、`lc` 消息通道、增量推送 |
| `ReviewView.swift` / `HistoryView.swift` / `TutorSheet.swift` | 待复习、历史课堂、追问 |
| `SettingsView.swift` | 设置窗（`Settings` scene，⌘,） |
| `AppModel.swift` | 唯一状态存储、增量合并、分区、历史、追问、导出 |
| `BackendClient.swift` / `BackendModels*.swift` | API v1 客户端与模型 |
| `BackendProcess.swift` | Process 拉起后端、stdout/stderr 逐行消费 |
| `SmokeRun.swift` / `WindowSnapshot.swift` | 自检脚本（仅调试用，环境变量触发） |
| `static/reading/*` | 阅读页（HTML/CSS/JS），由 `/reading/` 提供 |
| `scripts/build_native.sh` | 编译 + 组装 `.app` + ad-hoc 签名 |

## 二、实际使用的原生 API

- **导航**：`NavigationSplitView` + `List(.sidebar)`；系统自带侧边栏材质与折叠行为。
- **工具栏**：`ToolbarItem` / `ToolbarItemGroup`，按钮使用 `.buttonStyle(.glass)` 与 `.glassProminent`；
  状态胶囊为自定义视图 + `.glassEffect(.regular, in: .capsule)`。
- **设置**：`Settings` scene（自动获得 ⌘, 与菜单项）、`Form` + `.formStyle(.grouped)`、
  `Picker(.menu)`、`TextField(.roundedBorder)`、`SecureField`、`Toggle`、`LabeledContent`。
- **窗口**：`WindowGroup` + `.defaultSize` + `.windowToolbarStyle(.unified)`；`NSApplicationDelegate`
  在退出时调用后端 `/shutdown` 并等待 `stopped`。
- **导出**：`NSSavePanel`。
- **网页**：`WKWebView` + `WKUserContentController`（`lc` 通道）+ `evaluateJavaScript` 增量推送。

未使用 `NSGlassEffectView`（SwiftUI 的 `.glassEffect` 已覆盖当前需求）；未整页玻璃化，
玻璃仅出现在导航、工具栏与操作层，阅读内容保持白底。

## 三、后端接口使用

`/health`、`/api/v1/state`（增量/分页）、`/api/v1/status`、`/start|pause|resume|finish|shutdown`、
`/settings`、`/settings/test`、`/sessions`、`/session`、`/review`、`/review/update`、`/ask`、
`/jobs`、`/notes.md`。所有 POST 带 `Idempotency-Key`；退出以 stdout `stopped` 为准。

## 四、验证

```
$ LC_SMOKE=1 "native/build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
[smoke] 转写 3 段，概念 4 个
[smoke] 笔记：/…/notes/notes-20261021-105555-029508.md
[smoke] SMOKE OK
```

覆盖：后端 ready → 开始 → 3 段转写/4 张卡片 → **网页点击「标记疑问」经桥接生成复习项** →
暂停/继续 → 结束 → 生成笔记 → 历史课堂列表非空 → 退出且无残留进程。

设置窗：`LC_OPEN_SETTINGS=1` 验证 `openSettings()` 可打开，读到 `provider=glm model=glm-5.3`。

## 五、限制

- **截图**：`screencapture` 受屏幕录制权限限制；进程内 `cacheDisplay` 无法绘制工具栏按钮、
  WKWebView 合成层与侧边栏材质（布局与数据已验证，见 `[snapshot] web css size=880x708`）。
  需要实拍时请给终端授予「屏幕录制」。
- 真实麦克风与模型未在 `.app` 身份下验证（`LC_MODE=live` 已接，需要真机确认 TCC）。
- KaTeX 未引入；`ask` 的答案依赖后端云调用，本轮未消耗真实额度。
- 未做 90–120 分钟长课堂、内存/耗电、多显示器与输入法专项测试。

## 六、回退

原生版完全独立：删除 `native/` 与 `static/reading/`、去掉 `scripts/build_native.sh` 即可，
旧 `课堂伴侣.app`（pywebview）与其启动脚本不受影响。
