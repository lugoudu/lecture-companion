# 课堂伴侣 Native Backend API v1

实现：native_backend.py；API_VERSION=1，BACKEND_VERSION=1.0.1。本文是 DeepSeek harness / ZCode 的接口契约。

## 启动与存储

生产接入示例（Process.arguments 使用数组，不拼 shell 字符串）：

```sh
cd /Users/wangnan/ZCodeProject/lecture-companion
.venv/bin/python -u native_backend.py --port 0 --data-dir /Users/wangnan/ZCodeProject/lecture-companion
```

原生端可加 `--parent-pid <原生App的PID>`：父进程消失后，后端走正常保存退出流程。不是强杀机制；若保存失败，后端会保持运行以保全数据。

- 仅绑定 127.0.0.1；不限制 GLM/DeepSeek 联网。旧 companion.py 的网页/LAN 模式不变。
- `--port 0` 避免固定端口冲突，读取 ready 中实际地址。
- 默认数据目录是项目目录。配置、sessions、recordings、notes 在数据目录；static、glossary、hotwords 与默认模型发现仍使用代码目录。
- `--model-dir` 可指定模型目录；`--source file --file /absolute/test.wav` 支持文件测试，但启动后仍等待 /start。
- `--no-llm` 禁止本进程发起云模型操作，包括 API 内重新打开开关或连接测试。
- `--demo` 不使用麦克风、本地识别模型或云接口；追问返回固定演示回答。默认使用临时数据目录，进程结束后可被清理；要查看演示存档，显式指定一个新的测试目录，勿指定真实课堂数据目录。
- 单进程单节课。完成课堂后仍可复习；新课需启动新进程。

stdout 为逐行 JSON，stderr 为日志，原生端应持续消费两条管道，防止日志堵住进程。

```json
{"event":"ready","service":"lecture-companion","api_version":1,"backend_version":"1.0.1","pid":12345,"session_id":"…","base_url":"http://127.0.0.1:51324","data_dir":"…","ready":true,"demo":false,"closing":false,"safe_to_exit":false,"shutdown_error":"","capabilities":["delta-state","idempotency","manual-start","graceful-shutdown","legacy-web","glm","deepseek"]}
```

`ready` 仅表示 HTTP 服务可用，不表示麦克风已授权或模型已加载；模型/麦克风在 /start 后才使用。正常退出输出 `{"event":"stopped","session_id":"…","safe_to_exit":true}`，退出码 0。启动失败通常输出 startup_error 并以非零码退出；参数错误信息在 stderr，客户端也必须处理 ready 前进程退出。

## 通用约定

- JSON、UTF-8。API 路径前缀 `/api/v1`。成功响应一般含 `ok:true, api_version:1`；Markdown 下载除外。
- 错误：`{"ok":false,"api_version":1,"error":{"code":"invalid_state","message":"…"}}`，HTTP 400/403/404/409/500。
- `on/done/summarize` 必须是真正 JSON boolean。`line_id/card_id` 是正整数，review ID 与 job ID 是字符串。
- 请求体字节上限 425536 字节，超限返回 400 `request_too_long`。该墙只是滥用防护：真实文本契约是单段内容（转写行、笔记）不超过 30000 字符，超限返回 400 `text_too_long`；`/line/merge` 合并后的文本同样受 30000 字符约束。
- 带 `file` 参数的归档读取接口（`/api/v1/session`、`/api/v1/notes.md`、`/api/v1/audio`、`/api/v1/report`）在 `file` 是合法 `[0-9-]+` 名但文件不存在时统一返回 404、`session_not_found`；名字非法仍是 400 `invalid_request`。
- 所有 POST 建议带 `Idempotency-Key: <UUID>`。网络重试同一动作时复用 key，新动作换 key；相同 key 不同路径/内容返回 409。
- 幂等缓存只保留本进程最近 256 个成功接收的请求，不跨进程、不持久化；不能把很久以前的请求无限重放。
- job_id 表示任务已接收，必须查询任务状态，不能把 HTTP 200 当成完成。
- GET /health 提供同版本 health 数据；Host 必须使用返回的本机地址。跨源网页 POST 被拒绝；原生 URLSession 不发送 Origin 即可，嵌入网页使用同源地址。
- 错误/未知任务不要无限重试。服务断开后先检查 Process 状态；后端重启时清空旧 session 游标。

## 查询接口

| 方法/路径 | 参数 | 返回 |
|---|---|---|
| GET /health 或 /api/v1/health | 无 | 服务、版本、session_id、pid、ready、demo、closing、safe_to_exit、shutdown_error、capabilities |
| GET /api/v1/status | 无 | `state`：状态与数量，不包含 lines/cards/reviews 数组 |
| GET /api/v1/state | session_id、after_line、revision、limit | 下述增量结构 |
| GET /api/v1/settings | 无 | provider、profiles、llm_enabled、save_media、cloud_disabled；不返回密钥 |
| GET /api/v1/jobs?id=… | job_id | job_id、kind、key、status；完成后 result，失败后 error 字符串 |
| GET /api/v1/sessions | 无 | sessions 数组：file、started_at、lines 数量、reviews 数量、cards 数量、report 状态（idle/running/done/error，缺省 idle）、session_id、recordings_count（该课录音文件数）、recordings_bytes（该课录音字节数，无录音为 0）；顶层 total_bytes 为全部在档课堂录音字节合计；最近最多 100 条 |
| GET /api/v1/session?file=… | sessions 返回的 file，不带 .json | session：完整历史课堂。file 是合法 `[0-9-]+` 名但文件不存在时返回 404、`session_not_found`；名字非法仍是 400 `invalid_request`（/notes.md、/audio、/report 同语义，见通用约定） |
| GET /api/v1/notes.md | 可选 file，省略表示当前课 | UTF-8 Markdown 下载；保存对话框由原生端实现。file 名合法但文件不存在返回 404、`session_not_found` |

## 增量状态：唯一状态存储

首次请求 `/api/v1/state?limit=200`，后续使用上次成功应用的 session_id / next_line / revision。

```json
{
  "ok":true,"api_version":1,"session_id":"…","reset":true,
  "state":{"status":"running","started":true,"elapsed":"00:12","line_count":3,"card_count":2,"review_count":1,"partial":"正在说的话","in_rms":0.01,"in_peak":0.02,"paused":false,"save_on":true,"llm_on":true,"llm_ready":true,"provider":"glm"},
  "lines":[{"id":1,"t":"00:03","text":"课堂原文"}],
  "next_line":1,"has_more":true,"revision":4,"cards":[],"reviews":[]
}
```

上述 state 仅列部分字段。实际还包含 session_ts、session_id、started_at、source、engine、llm、note、save_file、summary、summary_status、summary_error、note_file、revision 等。

合并算法：

1. `reset=true` 清空本地课堂内容缓存，重新接收本次 lines/cards/reviews。session_id 改变、行游标越界、revision 超前都会 reset。
2. lines 是从 after_line 开始的**新增行**，按稳定 id 合并，不能把它当完整列表替换。
3. cards/reviews 为 null 表示未变化；非 null 是该集合的完整替换版本。空数组表示确实为空，不能与 null 混淆。
4. 用本次 state 更新状态栏。成功应用后才保存 next_line 和 revision。
5. has_more=true 时立即取下一页，直到追平；limit 默认 200，范围 1–1000。新卡片可能引用尚未分页加载的原句，先追平再跳转。
6. 同一时刻最多一个状态请求；正常采样间隔建议约 0.5–1.2 秒，最小化时可降频。不要让网页和原生两边各跑一份轮询。
7. 不把卡片、计时器或电平更新当作整块正文重绘；保留文本选择、滚动位置和展开状态。

集合保持现有结构：
- line：id, t, text。
- card：id, term, cat, ex, why, src, t, created_at, line_id（可空）, occurrences（line_id/t 列表）, context；可有 detail。
- review：id, title, t, line_id（可空）, pending_line, context, background, explanation, messages（role/content）, done。

## 操作接口

| POST 路径 | JSON body | 返回/语义 |
|---|---|---|
| /api/v1/start | `{}` | started、already；后台开始初始化，不保证此刻已能采集。观察 state.status |
| /api/v1/pause、/resume | `{}` | paused；仅运行/暂停中允许 |
| /api/v1/save | `{"on":true}` | on；开始前只保存偏好，不创建 WAV |
| /api/v1/llm | `{"on":true}` | on；需要已有服务商配置 |
| /api/v1/settings | `{"provider":"glm","base_url":"…","model":"…","api_key":"","on":true}` | settings；空 api_key 保留旧密钥；每个 provider 独立保存 |
| /api/v1/settings/test | 同设置的候选字段 | job_id；测试候选配置，不保存 |
| /api/v1/review | 可选 line_id / card_id / title | review；省略位置则标记当前原句/正在说的内容 |
| /api/v1/review/update | `{"id":"…","done":true}`，可加 title | ok；更新掌握状态 |
| /api/v1/ask | `{"review_id":"…","question":"…"}` | job_id；答案随后写入对应 review.messages |
| /api/v1/sessions/merge | `{"files":["20261021-193609-987133","20261021-195755-416285"]}` | file：新会话 stem；语义见「多课堂合并」一节 |
| /api/v1/finish | `{"summarize":true}`（默认 true） | job_id；停止录音、等待尾句、保存原文后可生成总结；进程不退出 |
| /api/v1/shutdown | `{"summarize":true}`（默认 true） | job_id；阻止新操作、等待已有任务、保存并退出进程 |

服务商名称仅 glm/deepseek。GLM Coding 地址、模型名称和当前选择来自配置，不要在原生端猜测或悄悄改成按量付费地址。读取设置只有 has_key，密钥文本框保持空白，用占位符提示“已配置，留空保留”。

finish 的 result 是笔记文件路径字符串（未开始则为空）；ask 的 result 为 `{"review_id":"…"}`；settings/test 的 result 为服务响应字符串；shutdown 的 result 为 `{"note_file":"…","safe_to_exit":true}`。job.error 是人类可读字符串，不同于顶层 API error 对象。

## 结束与退出

- `/finish` 后可以继续追问、标记、导出。总结失败会保存 summary_status=error 和 summary_error，原文、问题、笔记仍保留。任务成功保存不等于云总结成功，要同时检查 state.summary_status。
- 退出使用 `/shutdown`，等待 stdout stopped 和 Process 正常退出；不要收到 job_id 就杀进程。关闭 HTTP 时，最后一个 job 查询可能无法送达，所以进程通知是退出完成依据。
- 默认 ASR 收尾等待上限 20 秒，可用 --asr-stop-timeout 调整。超时先保存已知记录，任务报错，进程保持运行，不能宣称 safe_to_exit。
- 已接受的追问/设置测试会被等待；课堂自动解释线程也会被等待。网络任务可能持续数分钟，原生 UI 显示“正在保存”，不要设置几秒就强杀的定时器。
- 退出失败：GET health 查看 shutdown_error；解决问题后用**新的** Idempotency-Key 再 POST shutdown。失败后保持 closing，其他写操作返回 409，防止继续产生未保存任务。
- SIGTERM/SIGINT 和父进程消失也走保存流程。强制终止/系统断电仍不保证最后瞬间的数据落盘。
- “关闭窗口但留在后台”还是“退出应用”由原生端明确决定。原生 app 的普通 Quit 必须走 shutdown；无需引入默认后台录音行为。

## 网页兼容与前端接入责任

旧 `/state`、`/settings`、`/start` 等和静态页面仍可访问。旧 API 保留原始 JSON 结构，不自动变成 v1。旧页面自身仍全量轮询且加载现有 CSS 主题；它只是兼容入口，并不是原生 Liquid Glass 已完成。

推荐原生端拥有一份状态存储，再推送给新增的阅读适配页；阅读页通过 WKScriptMessageHandler 上报标记疑问、回看原句等意图，由原生端调用本 API。具体 JS 桥接由前端实现，后端不预设已存在 window 函数。

不要同时运行旧 companion.py --gui 和新 native_backend.py 来录同一节课；端口不同不代表两份后端会共享一节实时课堂。


## 阅读页面与静态资源（后端 1.0.1 新增）

原生 WKWebView 入口统一为 `ready.base_url + "/reading/"`，对应代码目录下的 `static/reading/index.html`。`/reading` 会 308 重定向到 `/reading/`，避免浏览器把相对资源解析到根目录。

整个 `static/reading/` 目录树通过 `/reading/` 前缀提供，不需要后端逐个登记文件名：

| 文件 | URL |
|---|---|
| static/reading/index.html | /reading/ 或 /reading/index.html |
| static/reading/bridge.js | /reading/bridge.js |
| static/reading/katex/katex.min.css | /reading/katex/katex.min.css |
| static/reading/katex/fonts/KaTeX_Main-Regular.woff2 | /reading/katex/fonts/KaTeX_Main-Regular.woff2 |

HTML 请使用 `src="bridge.js"`、`href="katex/katex.min.css"` 这样的相对路径，或显式 `/reading/...`。CSS 中 `url(fonts/...)` 会相对 CSS 自身地址正确解析。若保留页面名 reading.html，可放在 static/reading/reading.html 并访问 /reading/reading.html；根入口默认只找 index.html。

根路径 `/reading.html`、`/bridge.js`、`/katex/...` **不是这条路由的别名**。请将阅读页资源集中到该子目录并调整引用，不要继续向旧白名单添加名称。

支持查询串缓存标识（例如 ?v=2）、嵌套目录，以及 HTML/JS/CSS/SVG/WOFF/WOFF2/TTF/OTF 等 MIME。缺失文件、目录列表、非法 URL 编码、目录穿越和逃逸符号链接返回 404。路径归属按 Path 的目录组件判断，不使用字符串 startswith。旧静态页面/API 路由保持原行为。

部署后需要重启 native_backend.py 才加载新路由。后续往已存在的 reading 目录新增普通资源无需修改或重启后端；服务按每次请求读取文件。本轮只添加后端路由，没有创建前端阅读页或下载 KaTeX 资源，真实资源由前端作者提供。

## 课后报告（LC-002）

- `POST /api/v1/report`，JSON `{"regenerate": false, "file": "20261022-120000"}`，返回 `{job_id}`，通过 jobs 查询进度。`file` 可省略，省略时保持当前课堂行为；传入时只使用对应 `sessions/<file>.json` 的完整 lines、notes、reviews 生成。file 必须是匹配 `[0-9-]+` 的文件 stem（不含 .json），类型或格式非法返回 400；文件不存在返回 404、`session_not_found`（课堂记录不存在。）。
- `GET /api/v1/settings` 的顶层能力字段 `report_archive: true` 表示支持上述历史课堂生成接口，与 llm_enabled、save_media、cloud_disabled 同级；该字段不代表云模型已配置或允许调用。
- `GET /api/v1/report?file=...` 返回 `{report}`。省略 file 读取当前课堂；旧归档没有 report 时返回 idle。file 名合法但文件不存在返回 404、`session_not_found`（与 /session 统一）。历史任务受理前先将 report.status=running 原子落盘，GET 能读到运行状态。
- 同一目标（相同 file，或都省略 file）正在运行时复用同一 job_id，包括 regenerate=true；不同目标独立执行，无全局模型任务队列。已完成且 regenerate=false 返回包含已有 report 的完成任务，不重复调用模型。
- 历史生成仅写回该文件的 report 与成功替换时的 report_history，不改音频、转写、lines 或当前课堂 STATE。受理使用短临界区防止重复启动；JSON 读改写共享进程内持久化锁，临时文件写完后 rename，模型执行期间不持锁。完成时重新读取文件，保留期间落盘的其他字段；不提供多个后端进程同时写同一数据目录的协调。
- report 包含 markdown、status（idle/running/done/error）、generated_at、model、error。增量 `/state` 的顶层 report 与 cards 一样：null 不变，对象全量替换；变更会推进 revision。
- `/finish` 在转写收尾与原文保存之后自动发起报告（summarize=false 跳过云生成；需已配置模型）。报告有独立 job，finish 完成不代表报告完成。未配置模型可用手动请求得到明确 error；--no-llm 拒绝报告请求。
- 全文按 5500 字符分段，最多 3 个并行模型请求，每段包含原始时间戳；个人笔记、疑问也全部分段处理。分段生成结构化知识点，在本地保留全文并合并同名主题；只有概览再做分层概括。模型错误、非法 JSON 或无法定位的时间戳均视为失败，不保存半份报告。
- 每个新版本成功生成后，旧正文保留在课堂 JSON 的 report_history 中；失败保留原 report.markdown 与元信息，状态改为 error。没有历史版本切换 UI/API；notes.md 导出保持原有含义。
- 生成针对请求时的课堂快照；生成期间的后续转写/编辑需重新生成。历史课堂的 POST 生成经 `file` 参数支持（见上文），前端以 `report_archive` 能力字段判断可用性，不再存在“历史课堂不能 POST 生成”的限制。
- 分段生成进度经 jobs 暴露：`GET /api/v1/jobs` 的 `progress: {done, total}` 随段完成实时更新（受理即有 `{done: 0, total: N}`，旧后端无该字段）。进度只存在于任务侧，`GET /api/v1/report` 不带 progress——离开报告页再回来只能退回通用生成文案。
- 90 分钟课在 60 秒完成尚未实测，不作为超时承诺。网络慢时可离开报告页；退出流程等待已受理任务，超时保持后端运行。历史 running 状态只有在没有对应运行任务时，读取才显示中断 error；重试可重新生成。

## 多课堂合并（多课堂合并域 v1）

- `POST /api/v1/sessions/merge`，JSON `{"files":["<stem1>","<stem2>",…]}`，返回 `{file:"<新stem>"}`。files 必须是 ≥2 个互不相同、匹配 `[0-9-]+` 的会话 stem；类型/数量/格式非法返回 400；任一文件不存在返回 404、`session_not_found`。files 若包含后端进程**正在进行中**的当前课堂（stem 等于本会话 session_ts 且状态非 stopped/error）返回 409、`lesson_not_finished`，不落产物；崩溃遗留的陈旧非 stopped 历史会话不受此限，可照常合并。建议带 Idempotency-Key：同 key 重放返回同一结果，不重复建文件；换 key 再发会再生成一个新合并文件。
- **非破坏**：合并只新建 `sessions/<新微秒时间戳stem>.json`（temp+rename 原子写），所有源会话文件保持原样，仍正常出现在 GET /api/v1/sessions 列表并可直接加载。
- 合并顺序：按 started_at 升序拼接；started_at 只有分钟分辨率，同分钟时按文件名决胜，保证顺序稳定。
- 行 id 全局重编号 1..N（各行会话内 id 从 1 起，直接拼接必然冲突）。每行附 `source`（最初来源课堂 stem；嵌套合并——合并产物再被合并——时保留最内层，指向真实课堂而非中间合并 stem）；笔记 notes、疑问 reviews 的 line_id 按映射表重定向，映射不到的锚点置空（line_id 可空）。逐行 audio span 的 `source_session` 同样保留最内层，与 `source` 语义一致，展示来源时优先以此为准。
- 术语卡 cards 按归一化术语（去空白连字符、小写）去重：同名卡合并为一张，保留首见会话的字段，occurrences 汇聚去重并整体重定向；存活卡片重编 id 1..M，顶层 line_id/t/created_at 一并迁移。
- 时间戳 t 为课内相对时长，合并按源会话顺序做**累计偏移**（后续课堂加上前面课堂的总时长，取各源 elapsed 与最长行时间戳的较大值），使合并课堂的时间戳整体单调、报告「值得回看的位置」可唯一定位。原会话内的 t 保持相对关系。
- 新会话带全新 `session_id`、`session_ts`=新 stem、新 `started_at`（合并时刻）、`status='stopped'`；`report` 置 idle、`report_history` 清空、`removed_lines` 丢弃（陈旧行号，归档链路不消费）；顶层附 `merged_from`（按序的来源 stem 列表）。
- 合并产物走现有归档链路：可被 GET /api/v1/session 加载、生成报告（POST /api/v1/report）、导出 notes.md。
- **录音语义**：合并课堂自身没有录音——顶层 `recordings` 为空，enrich 的「恰好 1 条录音」近似 span 合成分支不适用于合并会话。逐行 audio span 保留原 file 并附 `source_session`；GET /api/v1/session 与 GET /api/v1/audio 会按 span 的 `source_session`（服务端快照事实，不信任请求参数）回到各来源课堂的 `recordings/lecture-<source>*.wav` 定位原录音，沿用目录安全检查。**可回放的前提是来源录音文件仍在**：来源录音被删后，该 span 不再带 url（阅读页有兜底提示），会话阅读不受影响。源会话自身从未开启保存录音（无 wav）时，合并课堂同样没有逐行回放。
