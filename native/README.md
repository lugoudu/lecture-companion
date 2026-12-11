# macOS 原生端说明（`native/`）

`native/` 目录是「课堂伴侣」的 macOS 原生桌面端工程，采用 **SwiftUI / AppKit 原生窗口与侧边栏 + 本地 Python 后端 + WKWebView 双栏阅读/报告页** 的混合架构。目前已完成核心听课、转写编辑、随堂笔记、录音回放、待复习追问、课后报告以及多课堂合并等功能。

## 环境要求与构建

- **系统与工具链**：macOS 26 SDK、Swift 6.2（见 `native/Package.swift`）。
- **Python 后端**：项目根目录下需已配置好 `.venv`（可运行根目录的 `bash setup.sh`）。

构建命令如下：

```sh
# 仅构建到 native/.build/，不会覆盖 ~/Applications 里正在使用的版本
bash scripts/build_native.sh                 # 默认 release 模式
bash scripts/build_native.sh debug           # debug 模式

# 构建并安装到 ~/Applications/（会刷新 LaunchServices 注册并重启 Dock 图标缓存）
bash scripts/build_native.sh --install
```

构建完成后可直接打开或从命令行运行（直接运行二进制文件可以在终端看到实时日志输出）：

```sh
open "native/.build/课堂伴侣 Native Preview.app"

# 带 stdout/stderr 输出启动（同样能正常解析 Bundle.main）
"native/.build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
```

> 说明：`build_native.sh` 会在打包时将项目根目录写入 `Info.plist` 的 `LCProjectRoot`，并使用 ad-hoc 签名；同时会将构建目录里的 `.app` 从 LaunchServices 注销，以免和 `~/Applications` 中安装的版本抢占启动台入口。

## 调试与自检环境变量

原生应用在启动时支持通过环境变量切换运行模式或执行无人值守自检：

| 环境变量 | 说明 |
|---|---|
| `LC_MODE=live \| demo` | 默认 `live`（连接真实麦克风与本地模型）；测试或演示时请明确设为 `demo`，使用固定模拟数据且完全不读写用户课堂目录 |
| `LC_AUTOSTART=1` | 后端就绪后自动触发「开始上课」，适合自动化验证或截图 |
| `LC_SMOKE=1` | 运行内置端到端冒烟流程（启动 → 模拟转写与概念 → 标记疑问 → 暂停/继续 → 结束 → 生成笔记 → 检查历史列表 → 安全退出），全部通过后输出 `SMOKE OK` |
| `LC_SNAPSHOT=/tmp/x.png` | 等待界面渲染后通过进程内 `cacheDisplay` 导出窗口截图并退出（免去系统录屏权限弹窗） |
| `LC_SNAPSHOT_DELAY=6` | 配合 `LC_SNAPSHOT` 使用，截图前等待的秒数（默认 `4`） |
| `LC_OPEN_SETTINGS=1` | 启动后自动弹出设置窗口，用于验证配置加载 |
| `LC_ROOT=/path/to/repo` | 手动指定项目根目录，覆盖默认的 `LCProjectRoot` 及向上探测逻辑 |

一条命令跑通完整演示链路自检：

```sh
LC_SMOKE=1 "native/.build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
```

也可以运行与主工程同步的 Swift 集成探针和桥接测试（无需打包 `.app`）：

```sh
python3 scripts/dev.py native-check
```

## 架构与模块说明

- **进程与生命周期管理（`BackendProcess.swift`、`AppModel.swift`）**：启动时通过参数数组拉起 `.venv/bin/python -u native_backend.py --port 0 --parent-pid <pid>`（演示模式追加 `--demo`），不拼接 shell 字符串。持续异步读取 `stdout` 逐行 JSON（处理半包/多行）与 `stderr` 日志（内存中保留最近 400 行供「后端日志」面板查看）。退出应用或切换「新课堂」时调用 `/api/v1/shutdown` 并等待后端输出 `stopped` 事件与进程自然退出，确保尾句转写、已触发的异步任务与课堂存档完整落盘。
- **单一数据源与增量同步（`AppModel.swift`、`BackendClient.swift`）**：原生端是唯一的轮询方，定时拉取 `/api/v1/state` 并做增量合并（`reset` 清空本地状态、`lines` 按稳定 ID 追加或原位更新、`cards/notes/reviews/report` 支持 `null` 跳过、`has_more` 自动翻页追平）。所有写入操作均附带 `Idempotency-Key`，避免网络重试造成重复提交。
- **主界面布局（`ContentView.swift`）**：左侧为 `NavigationSplitView` 侧边栏，包含四个核心分区（**听课**、**课后报告**、**待复习**、**历史课堂**）以及最近 12 节历史课堂的快捷入口；顶部工具栏展示录音状态与计时，并提供开始、暂停/继续、结束、课后报告、新课堂、字号调整、笔记导出、设置以及后端日志等操作。
- **双栏阅读与课后报告视图（`ReadingWebView.swift`、`ReportWebView.swift`）**：
  - 阅读页加载 `static/reading/index.html`，由原生端通过 `evaluateJavaScript` 增量推送转写、概念、笔记、录音列表与已标记行；用户在网页中的编辑、合并、撤销、记笔记、标记疑问与追问意图通过 `window.webkit.messageHandlers.lc` 回传给原生端统一执行。
  - 报告页加载 `static/reading/report.html`，支持生成进度展示、失败后保留上次成功正文、点击报告中的时间戳跳回对应原句，以及导出为 Markdown 文件。
- **待复习、追问与历史管理（`ReviewView.swift`、`TutorSheet.swift`、`HistoryView.swift`）**：支持勾选掌握状态、跳转到原句位置、打开追问弹窗向 AI 助教提问；历史课堂支持多选合并为一节连堂课、「接着上这节课」（将历史原文作为只读前缀继续录制新课）、重命名、删除（可选是否同时删除录音）以及在 Finder 中高亮打开对应录音文件。
- **设置窗口（`SettingsView.swift`）**：通过 `Settings` scene（快捷键 `⌘,`）打开，采用 macOS 即改即生效的分组表单。支持切换 GLM / DeepSeek 服务商、单独测试连接、开关自动解释与录音/转写保存；已保存的 API Key 不会回填到输入框或写入日志，留空即可保持原密钥不变。

## 已知限制与注意事项

- **屏幕截图限制**：系统 `screencapture` 会受 macOS 屏幕录制权限（TCC）拦截；而内置的 `LC_SNAPSHOT` 使用进程内 `cacheDisplay`，能完整渲染内容区，但无法抓到工具栏系统按钮与部分 WebKit 合成层，需要实机视觉验收时仍需手动截图或为终端授予录屏权限。
- **权限与签名**：目前构建脚本使用 ad-hoc 签名，重新构建并覆盖安装后，macOS 隐私权限（如麦克风权限）有时可能需要重新确认一次。真实麦克风采集权限必须通过 `.app` 包实机验证，不能用命令行或 `demo` 模式替代。
- **数学公式渲染**：阅读页后端已经开放了子目录静态资源与 `woff2` 字体 MIME 支持，但仓库内目前尚未内置 KaTeX 字体与脚本文件；如有需要可直接将 `katex/` 放到 `static/reading/` 并在模板中引入。
- **长课与云端调用验证**：设置、历史、复习、追问、编辑、合并、报告生成等链路均已在演示模式与测试环境中跑通，但真实云端额度消耗和 90–120 分钟连续长课堂的真机稳定性仍需在真实上课环境下持续观察。
