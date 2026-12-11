# WebKit 阅读与报告页桥接协议（v1）

原生端通过 `WKWebView` 嵌入 `static/reading/` 下的静态页面，由后端通过 `ready.base_url + "/reading/"` 提供访问。本协议约束原生层与网页之间的双向通信，如有接口变动，需要同步更新：

- 网页侧：`static/reading/bridge.js`（阅读页）、`static/reading/report.js`（课后报告页）
- 原生侧：`native/Sources/LectureCompanionNative/ReadingWebView.swift`、`ReportWebView.swift`、`AppModel.swift`

## 设计约定

1. **状态唯一，网页不主动轮询**：业务状态（转写、概念卡片、随堂笔记、已标记状态、课后报告）统一由原生端轮询 `/api/v1/state` 后增量推送，避免网页端重复轮询导致状态分叉。网页只在点击回放录音时向同源 `/api/v1/audio` 发起媒体请求（支持 HTTP `Range`）。
2. **网页负责展示与回传意图**：网页不直接调用业务写接口，而是通过 `window.webkit.messageHandlers.lc.postMessage(...)` 把用户操作意图交给原生端，由原生端调用 `/api/v1/*` 并在必要时返回回执。
3. **版本兼容与安全渲染**：消息体统一携带版本号字段 `v`（当前为 `1`）；遇到未知的 `type` 或多余字段应直接忽略，不抛异常也不阻塞页面。推送到页面的所有文本都通过 `textContent` 写入，不使用 `innerHTML` 拼接用户内容。

---

## 一、阅读页（`static/reading/index.html`）

### 1. 原生 → 网页（`evaluateJavaScript` 调用 `window.LC.*`）

在网页加载完成并主动发送 `ready` 消息之前，原生端不会执行推送，以免脚本尚未挂载而触发 `undefined` 异常。

| 方法 | 参数 | 说明 |
|---|---|---|
| `LC.resetSession(isReadOnly)` | `bool` | 切换会话或首次同步前清空页面状态（转写行、卡片、前情前缀、笔记、已标记集合、播放器及编辑回执队列），同时切换只读模式并重置自动跟随 |
| `LC.setState(obj)` | `{status, elapsed, started, paused, partial}` | 同步轻量运行状态，用于控制「正在识别」提示条、可编辑门槛（课堂结束后只读）以及开始录音时自动暂停正在播放的回放音频 |
| `LC.appendLines(arr)` | `TranscriptLine[]` | 按稳定 `id` 追加新转写段落；若 `id` 已存在则原位更新文本，不破坏用户选区与滚动位置 |
| `LC.updateLines(arr)` | `TranscriptLine[]` | 仅更新页面上已经存在的 `id` 对应段落（供第二遍校正改写文本时调用） |
| `LC.removeLines(ids)` | `number[]` | 移除已被合并或删除的段落节点（在一次状态同步中，应先执行 `removeLines`，再执行 `appendLines`） |
| `LC.setPrefixLines(arr)` | `TranscriptLine[]` | 在转写区顶部展示上一节历史课堂的只读前情文本（「接着上这节课」场景）；传空数组可清除 |
| `LC.setCards(arr)` | `ConceptCard[]` | 概念卡片集合的完整替换，页面内部按 `id` 做差量更新以保留现有节点；`src == "llm"` 显示为「AI 解释」，其余显示为「课程词典」 |
| `LC.setNotes(arr)` | `LessonNote[]` | 随堂笔记全量替换；挂在具体 `line_id` 下的笔记会紧跟对应段落显示，未绑定段落的整节课笔记显示在末尾 |
| `LC.setMarks(ids)` | `number[]` | 全量替换带未完成复习项的行 `id` 集合，用于保持行内「已标记疑问」状态常显 |
| `LC.setRecordings(arr)` | `LessonRecording[]` | 更新整节录音选择器选项（`{file, url, duration}`），供暂停后或历史课堂播放完整录音 |
| `LC.setFontScale(n)` | `number`（`1` / `1.15` / `1.3`） | 写入 CSS 变量 `--font-scale`，缩放正文与卡片字号 |
| `LC.setTheme(s)` | `"light"` / `"dark"` | 切换 `body[data-theme]`（原生端默认浅色白底） |
| `LC.scrollToLine(id)` | `number` | 暂时关闭自动跟随，将目标段落滚动到视口中央并高亮闪烁 2.2 秒 |
| `LC.setFollow(b)` | `bool` | 控制是否自动滚动跟随最新转写 |
| `LC.actionResult(res)` | `{requestId, error}` | 返回编辑或笔记类操作的保存结果；`error` 为空字符串表示成功，页面随后收起编辑框；非空时提示错误并保留用户草稿 |

#### 常用数据字段说明

- **`TranscriptLine`**：包含必填字段 `id`、`t`、`text`，以及可选字段 `locked`（是否已被人工编辑锁定）、`provisional`（是否仍在等待第二遍校正）、`first_pass_text`（首次识别原文）、`revisions`（编辑历史栈）和 `audio`（音频区间数组 `[{file, start, end, approximate, url}]`，时间单位为秒）。
- **录音播放地址**：同源 `/api/v1/audio?recording=<文件名>&file=<历史课堂stem>`；当前课堂可省略 `file`。历史课堂若只有单一录音且缺少样本级索引，后端会生成带 `approximate: true` 的近似区间（界面标注“约”）。

### 2. 网页 → 原生（`window.webkit.messageHandlers.lc.postMessage`）

| `type` | 载荷字段 | 原生端处理 |
|---|---|---|
| `ready` | `—` | 标记网页已就绪，重置推送游标并触发一次全量同步 |
| `intent` | `name: "mark", lineId` | 调用 `POST /api/v1/review`，将对应原句加入待复习；随后由状态轮询带回 `reviews` 与 `marks` |
| `intent` | `name: "ask", cardId` | 根据卡片关联的 `line_id` 创建或获取复习项，并打开原生追问面板（`TutorSheet`） |
| `intent` | `name: "editLine", lineId, text, requestId` | 调用 `POST /api/v1/line/update`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "mergeLines", lineIds: [a, b], requestId` | 调用 `POST /api/v1/line/merge`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "undoLine", lineId, requestId` | 调用 `POST /api/v1/line/undo`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "addNote", lineId?, text, requestId` | 调用 `POST /api/v1/note`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "updateNote", id, text, requestId` | 调用 `POST /api/v1/note/update`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "deleteNote", id, requestId` | 调用 `POST /api/v1/note/delete`，完成后通过 `LC.actionResult` 回传结果 |
| `intent` | `name: "follow", value` | 预留意图，目前由网页端直接管理滚动状态 |
| `error` | `message` | 记录到原生运行日志，便于排查页面脚本异常 |

> 浏览器本地调样式时，可在仓库根目录起一个静态服务（例如 `python3 -m http.server`），然后访问 `/reading/?mock=1`，页面会自动加载内置演示数据并模拟第二遍校正。

---

## 二、课后报告页（`static/reading/report.html`）

课后报告页复用同一套 `lc` 消息通道，用于渲染当前课堂或历史课堂的 Markdown 报告：

### 1. 原生 → 网页

| 方法 | 参数 | 说明 |
|---|---|---|
| `LC.setReport(payload)` | `{markdown, status, generated_at, model, error, progress?}` | 更新报告页面状态（`idle` / `running` / `done` / `error`）。生成失败时若保留有旧版 `markdown`，页面会提供「查看上次报告」入口 |
| `LC.setFontScale(n)` | `number` | 同步正文排版缩放比例 |

### 2. 网页 → 原生

| `type` | 载荷字段 | 原生端处理 |
|---|---|---|
| `ready` | `—` | 标记报告页就绪并立即推送一次当前目标的报告状态 |
| `intent` | `name: "generateReport"` | 触发当前课堂或当前归档课堂的报告生成任务 |
| `intent` | `name: "leaveReport"` | 返回「听课」或「历史课堂」页面 |
| `intent` | `name: "jumpToTime", t` | 查找对应时间戳 `t` 的转写行并切回阅读页定位高亮（支持 `100:05` 这类超过 99 分钟的三位数分钟格式） |
