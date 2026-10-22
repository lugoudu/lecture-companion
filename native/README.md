# native/ — 课堂伴侣原生预览版（第一里程碑进行中）

SwiftUI/AppKit 外壳 + 本机 Python 后端 + WKWebView 阅读页。
覆盖 `REFACTOR_PLAN.md` 的 B1–B8（B9 的完整演示链路已用 `LC_SMOKE` 自动跑通）。

## 构建与运行

```sh
bash scripts/build_native.sh                 # release，产出 .app 到 native/.build/
open "native/.build/课堂伴侣 Native Preview.app"

# 直接跑可看 stdout（同一份 bundle，Bundle.main 解析正常）
"native/.build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
```

产物：`native/.build/课堂伴侣 Native Preview.app`（隐藏目录，不参与启动台索引），ad-hoc 签名，不覆盖旧版。

## 调试开关（环境变量）

| 变量 | 作用 |
|---|---|
| `LC_MODE=live` | 接真实麦克风/模型（默认真实模式；测试用 `LC_MODE=demo`） |
| `LC_AUTOSTART=1` | 后端 ready 后自动点「开始」，便于无人值守截图 |
| `LC_SMOKE=1` | 端到端自检：开始→转写→暂停→继续→结束→退出，末行 `SMOKE OK` |
| `LC_SNAPSHOT=/tmp/x.png` | 把窗口内容渲染成 PNG 后退出（进程内 `cacheDisplay`，免屏幕录制权限） |
| `LC_SNAPSHOT_DELAY=6` | 截图前等待秒数，默认 4 |
| `LC_OPEN_SETTINGS=1` | 启动后自动打开设置窗（验证用） |
| `LC_ROOT=/path/to/repo` | 覆盖项目根目录探测（默认从 Bundle 向上找 `native_backend.py`） |

```sh
# 一条命令验收
LC_SMOKE=1 "native/.build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
```

## 已实现

- `Process` 拉起 `.venv/bin/python -u native_backend.py --port 0 --demo --parent-pid …`，参数数组、不拼 shell。
- stdout 逐行解析（含拆包），stderr 持续消费并保留最近 400 行；ready/stopped/startup_error/异常退出都转成 UI 状态。
- 唯一状态存储：`/api/v1/state` 增量合并（reset 清空、lines 按 id 追加、cards/reviews 的 null 语义、has_more 追平）。
- 原生工具栏：状态胶囊（阶段 + 计时）、开始/暂停/继续/结束，`.glass` / `.glassProminent` 系统玻璃；窗口标题栏为系统 Liquid Glass。
- 退出走 `/shutdown` 并等待 `stopped`，超时兜底 12 秒才强制终止；未开始就关闭不会产生空课堂。

## 阅读页

`WKWebView` 载入 `ready.base_url + "/reading/"`，页面位于 `static/reading/`
（`index.html` / `reading.css` / `bridge.js`）。网页不轮询、不发 HTTP，只渲染原生推送的状态；
「标记疑问」经 `window.webkit.messageHandlers.lc` 回到原生，再调用 `/api/v1/review`。
协议见 `docs/READING_BRIDGE.md`。

浏览器内单独调样式：`python3 -m http.server` 后打开 `/reading/?mock=1`。

## 界面结构

- 侧边栏：听课 / 待复习 / 历史课堂（`NavigationSplitView`）
- 工具栏：状态胶囊、开始/暂停/结束、更多菜单（导出、字号、日志）
- 设置窗：`Settings` scene（⌘,），`Form(.grouped)`，改动立即生效，无保存按钮
- 阅读区：WKWebView + `static/reading/`，概念与转写双列

## 已知限制 / 未完成

- **截图**：`screencapture` 被 TCC 拦，`LC_SNAPSHOT` 的 `cacheDisplay` 拍不到工具栏按钮的图层（内容区正常），
  工具栏按钮的实拍需要手动截一次，或给终端授予「屏幕录制」。
- 阅读页已接入；KaTeX 未引入（当前课堂数据里没有公式）。
- 设置、历史、复习、追问、导出已实现；未做真实云调用与长课堂验证。
- 真实麦克风权限未验证（需要 `.app` 身份下真机测试）。
- 只用 ad-hoc 签名；重新构建后 TCC 可能重新询问麦克风权限。
