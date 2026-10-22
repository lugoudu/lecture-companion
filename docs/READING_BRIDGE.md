# 阅读页桥接协议 v1（WKWebView ⇄ Swift）

范围：`static/reading/` 由原生端用 `ready.base_url + "/reading/"` 载入。
本文件是前端与原生端之间的接口契约；修改需同时改 `static/reading/bridge.js`
与 `native/Sources/LectureCompanionNative/ReadingWebView.swift`。

## 分工前提

- **网页不发起任何 HTTP 请求**。状态由原生轮询 `/api/v1/state` 后推送，全局只有一份轮询、一份状态存储。
- 网页只负责渲染与把用户意图回传；所有写操作由原生调用 `/api/v1/*`。
- 所有消息带 `v`（当前 1）。未知 `type` / 未知字段一律忽略，不抛异常、不阻塞。

## 原生 → 网页

通过 `evaluateJavaScript` 调用 `window.LC.*`。网页加载完成并发出 `ready` 之前，原生不推送
（避免页面脚本未就绪时的 `undefined` 异常）。

| 方法 | 参数 | 语义 |
|---|---|---|
| `LC.setState(obj)` | `{status, elapsed, started, paused, partial}` | 轻量状态；只用于「正在识别」和空态判断，不重绘正文 |
| `LC.appendLines(arr)` | `[{id, t, text}]` | 按 `id` 追加或原位更新正文；修订不新增行或强制滚动 |
| `LC.setCards(arr)` | 卡片数组（见下） | 概念的**完整替换**；页面按 `id` 做差量，保留已有节点与滚动位置 |
| `LC.setFontScale(n)` | `1` / `1.15` / `1.3` | 写入 CSS 变量 `--font-scale` |
| `LC.setTheme(s)` | `"light"` / `"dark"` | 切换 `body[data-theme]`；原生默认浅色 |
| `LC.scrollToLine(id)` | 行 id | 定位并高亮（2.2 秒后自动取消高亮） |
| `LC.setFollow(b)` | bool | 自动跟随开关 |

卡片字段（与 `/api/v1/state` 的 `cards` 一致）：`id, term, ex, src, t, line_id, context, why?`。
`src` 为 `llm` 时页面显示「AI 解释」，其余显示「课程词典」。

## 网页 → 原生

通过 `window.webkit.messageHandlers.lc.postMessage(obj)`。

| type | 字段 | 原生行为 |
|---|---|---|
| `ready` | — | 记录「页面就绪」，重置增量游标并全量推送一次 |
| `intent` | `name: "mark", lineId` | 调 `POST /api/v1/review {line_id}`，随后轮询自然带回 `reviews` |
| `intent` | `name: "ask", cardId` | 预留（第二里程碑接追问弹窗），当前只写日志 |
| `intent` | `name: "follow", value` | 预留；当前页面自己处理滚动 |
| `error` | `message` | 打印到原生日志，便于排查 |

## 已知边界

- `reviews` 目前不推给网页：第二里程碑的「待复习」仍由原生列表承载。
- 公式（KaTeX）尚未引入：`static/reading/` 已支持子目录与 `woff2` MIME，
  需要时把 `katex/` 放进该目录并在 `index.html` 引用即可，无需改后端。
- 推送给网页的文本一律走 `textContent`，不使用 `innerHTML` 拼接用户内容。

## 2026-10-21 补充

`LC.resetSession(readOnly)` 清空转写、卡片、前缀和临时状态，切换会话必须先调用。`/api/v1/state` 的 `updated_lines` 携带游标之前发生修订的行；原生合并后仍使用 `LC.appendLines` 发送，网页按稳定 ID 更新。历史模式不显示写入操作。

## 2026-10-22：编辑、笔记与录音扩展

`TranscriptLine` 透传可选 locked、provisional、first_pass_text、revisions、audio。audio 是 `{file,start,end,approximate,url}` 数组，时间单位为秒。历史兼容信息仅在响应副本生成。

原生推送新增 `LC.removeLines(ids)`、`LC.setNotes(notes)`、`LC.setRecordings(recordings)`。先移除旧行，再更新保留行；notes 为全量替换。活动编辑框保留自己的草稿，直到请求成功回执才关闭。

网页意图 editLine / mergeLines / undoLine / addNote / updateNote / deleteNote 使用需求文档载荷，额外带 requestId。原生通过 `LC.actionResult({requestId,error})` 回执，error 空字符串表示保存成功。网页仅对录音媒体发 HTTP 请求，业务状态仍由原生统一轮询。

录音 URL 为同源 `/api/v1/audio?recording=文件名&file=历史课堂标识`，当前课堂省略 file。支持 Range；历史标识使用现有会话文件 stem，不带 .json。resetSession 会取消播放并清空编辑回执队列。
