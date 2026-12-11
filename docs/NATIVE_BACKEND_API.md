# 课堂伴侣本地后端 API v1 接口文档

- **实现入口**：`native_backend.py`（核心逻辑与持久化在 `companion.py`、`transcript_tools.py`、`recording_access.py`、`reporting.py`、`learning.py`）
- **当前版本**：`API_VERSION = 1`，`BACKEND_VERSION = 1.0.1`
- **机器可读契约**：核心结构亦同步在 `docs/native-backend.openapi.json`（可通过 `scripts/generate_api_schema.py` 生成）

---

## 1. 进程启动、目录与生命周期

推荐由原生端通过参数数组直接拉起子进程（不要拼接 shell 字符串），并使用 `--port 0` 让系统分配空闲的本地回环端口：

```sh
.venv/bin/python -u native_backend.py --port 0 --data-dir /path/to/data --parent-pid <原生AppPID>
```

### 关键运行参数与约定

- **仅限本地回环**：HTTP 服务固定绑定在 `127.0.0.1`，不向局域网开放（不影响后端向 GLM / DeepSeek 发起云端请求）。旧版 `companion.py` 的局域网/网页模式不受影响。
- **代码与数据分离**：`--data-dir` 指定 `config.json`、`sessions/`、`recordings/` 与 `notes/` 所在位置（默认取项目根目录）；静态页面、`glossary.json`、`hotwords.txt` 与默认模型发现仍基于代码目录。
- **文件回放与无云端模式**：支持 `--source file --file /abs/path.wav` 与 `--model-dir` 做文件识别测试（启动后依然等待 `/api/v1/start` 才开始读取）；传入 `--no-llm` 会禁止本进程发起任何云端请求，包括开关 AI 助教与测试连接。
- **演示模式（`--demo`）**：完全不调用麦克风、本地模型或云端接口，追问返回固定演示文本；默认写入临时数据目录并在进程结束后清理。如需保留演示存档供排查，请显式指定独立的测试 `--data-dir`，切勿指向真实课堂目录。
- **单进程单节课**：每个后端进程只服务一节课堂。点击「结束课堂」（`/finish`）后仍可继续查看、追问与导出；若要开始下一节新课，由原生端正常关闭当前后端后重启新进程。
- **父进程看护**：指定 `--parent-pid` 后，一旦父进程退出，后端会自动走正常的保存与收尾流程（并非直接强杀；若保存失败，后端会保持运行以尽量保全数据）。

### 标准输出与退出协议

后端的 `stdout` 为逐行 JSON 事件流，日志与模型输出全部走 `stderr`。客户端必须持续消费两条管道，避免缓冲区写满阻塞进程。

1. **启动就绪**：HTTP 服务监听成功后，向 `stdout` 输出一行 `ready` 事件：

```json
{
  "event": "ready",
  "service": "lecture-companion",
  "api_version": 1,
  "backend_version": "1.0.1",
  "pid": 12345,
  "session_id": "...",
  "base_url": "http://127.0.0.1:51324",
  "data_dir": "...",
  "ready": true,
  "demo": false,
  "closing": false,
  "safe_to_exit": false,
  "shutdown_error": "",
  "capabilities": ["delta-state", "idempotency", "manual-start", "graceful-shutdown", "legacy-web", "glm", "deepseek"]
}
```

> 注意：`ready` 仅表示 HTTP 服务已可接收请求，不代表麦克风已授权或 ASR 模型已加载完毕；采集设备与识别模型会在调用 `/api/v1/start` 后才初始化。

2. **启动失败**：若初始化阶段出错，通常输出 `{"event":"startup_error","error":"..."}` 并以非零退出码退出；部分参数错误会写到 `stderr`，客户端同样需要处理 `ready` 之前进程退出的情况。
3. **正常退出**：收尾完成后输出 `{"event":"stopped","session_id":"...","safe_to_exit":true}` 并以退出码 `0` 退出。

---

## 2. 通用请求与错误处理约定

- **编码与路径**：所有 JSON 接口均使用 UTF-8，业务路由前缀为 `/api/v1`。除 Markdown 下载和音频流外，成功响应一般包含 `ok: true, api_version: 1`。
- **错误响应格式**：返回 HTTP `400` / `403` / `404` / `409` / `500`，响应体为：
  ```json
  {"ok": false, "api_version": 1, "error": {"code": "invalid_state", "message": "人类可读提示"}}
  ```
- **严格类型校验**：`on`、`done`、`summarize`、`regenerate` 必须为 JSON 布尔值；`line_id`、`card_id` 必须为正整数（仅 `/note` 显式传入 `null` 时例外）；`review_id`、`job_id` 为字符串。
- **体积与长度上限**：POST 请求体上限为 `425536` 字节（超限返回 `400 request_too_long`）；单段转写文本、合并后文本或单条笔记内容上限为 `30000` 字符（超限返回 `400 text_too_long`）。
- **归档文件标识语义**：带 `file` 参数的接口（`/session`、`/notes.md`、`/audio`、`/report`）要求 `file` 为匹配 `[0-9-]+` 的会话文件 stem（不含 `.json`）。格式非法返回 `400 invalid_request`，格式合法但文件不存在统一返回 `404 session_not_found`。
- **幂等性（`Idempotency-Key`）**：建议所有 POST 请求在 Header 中携带 `Idempotency-Key: <UUID>`。网络重试同一动作时请复用同一个 Key，发起新动作请生成新 Key；同一 Key 若对应不同路径或不同请求体，将返回 `409`。进程内最多缓存最近 `256` 个成功受理的 Key，不跨进程持久化。
- **异步任务**：返回 `job_id` 表示任务已被受理，不代表执行完成，需要轮询 `/api/v1/jobs?id=...` 获取进度与结果。遇到无法恢复的错误或未知任务时，不要无限死循环重试。
- **Host 与 Origin 安全检查**：请求必须使用后端返回的本机地址作为 `Host`。来自跨源网页的 POST 请求会被拒绝（`403 invalid_origin`）；原生 `URLSession` 不发送 `Origin` 即可，嵌入 `WKWebView` 中的页面使用同源地址。

---

## 3. 查询接口（GET）

| 路径 | 查询参数 | 说明与返回摘要 |
|---|---|---|
| `/health` 或 `/api/v1/health` | 无 | 服务存活与生命周期状态（`service`、`backend_version`、`session_id`、`pid`、`ready`、`demo`、`closing`、`safe_to_exit`、`shutdown_error`、`capabilities`） |
| `/api/v1/status` | 无 | 轻量运行状态对象 `state`（不含 `lines`、`cards`、`reviews` 等大数组） |
| `/api/v1/state` | `session_id`、`after_line`、`revision`、`limit` | 增量状态同步（详见第 4 节） |
| `/api/v1/settings` | 无 | 当前服务商（`provider`）、各服务商配置摘要（`profiles`，含 `base_url`、`model`、`has_key`，**绝不返回明文密钥**）、`llm_enabled`、`save_media`、`cloud_disabled`、`report_archive` |
| `/api/v1/jobs` | `id=<job_id>` | 异步任务状态：`job_id`、`kind`、`key`、`status`（`running`/`done`/`error`），可选 `progress: {done, total}`、`result`、`error` |
| `/api/v1/sessions` | 无 | 最近最多 100 节历史课堂摘要列表 `sessions`（含 `file`、`started_at`、`lines`、`reviews`、`cards`、`report`、`session_id`、`recordings_count`、`recordings_bytes`）及顶层 `total_bytes` |
| `/api/v1/session` | `file=<stem>` | 加载完整历史课堂详情 `session` |
| `/api/v1/notes.md` | `file=<stem>`（可选） | 导出当前课堂或指定历史课堂的 Markdown 笔记（含转写、随堂笔记、疑问与追问记录） |
| `/api/v1/report` | `file=<stem>`（可选） | 读取当前课堂或指定历史课堂的课后报告 `{report}`；历史存档无报告时返回 `idle` 占位结构 |
| `/api/v1/audio` | `recording=<文件名>`、`file=<stem>`（可选） | 只读输出指定课堂的 WAV 录音文件流，支持 HTTP `Range` 分片读取；当前课堂省略 `file` |

---

## 4. 增量状态同步算法（`/api/v1/state`）

原生端应作为唯一的轮询方，建议每 `0.5–1.2` 秒请求一次（窗口最小化时可适当降频），不要让网页侧同时发起第二份轮询。首次请求可使用 `/api/v1/state?limit=200`，之后每次携带上一次成功应用后的 `session_id`、`next_line`（作为 `after_line`）和 `revision`：

```json
{
  "ok": true,
  "api_version": 1,
  "session_id": "...",
  "reset": true,
  "state": {
    "status": "running",
    "started": true,
    "elapsed": "00:12",
    "line_count": 3,
    "card_count": 2,
    "review_count": 1,
    "partial": "正在识别的句子",
    "in_rms": 0.01,
    "in_peak": 0.02,
    "paused": false,
    "save_on": true,
    "llm_on": true,
    "llm_ready": true,
    "provider": "glm"
  },
  "lines": [{"id": 1, "t": "00:03", "text": "课堂原文"}],
  "updated_lines": [],
  "removed_lines": [],
  "next_line": 1,
  "has_more": true,
  "revision": 4,
  "cards": [],
  "notes": [],
  "reviews": [],
  "report": null
}
```

### 客户端合并步骤

1. **检查 `reset`**：若 `reset == true`（通常因 `session_id` 切换、游标越界或版本回退触发），先清空本地缓存的课堂数据，再应用本次返回。
2. **删除与增量更新行**：先根据 `removed_lines` 移除已被合并或删除的行 `id`；再将 `lines`（新增行）与 `updated_lines`（修订/编辑/合并后的保留行）按稳定 `id` 合并进本地列表，切勿把 `lines` 当作全量替换。
3. **处理集合字段的 `null` 语义**：`cards`、`notes`、`reviews`、`report` 为 `null` 时表示“自上次以来未变化”，保持本地不变；非 `null` 时表示该字段的完整替换版本（空数组 `[]` 代表集合确实为空，注意不要与 `null` 混淆）。
4. **更新状态栏与游标**：用 `state` 更新界面状态（不要因电平或计时器刷新重绘正文 DOM，以免打断选区与滚动），确认全部应用成功后保存 `next_line` 与 `revision`。
5. **追平分页**：若 `has_more == true`，立即继续拉取下一页直到追平（`limit` 默认 `200`，允许范围 `1–1000`）。注意在追平之前先不要根据新卡片的 `line_id` 强制跳转，以免目标段落尚未拉回。

---

## 5. 操作接口（POST）

### 5.1 课堂控制、设置与复习

| 路径 | 请求体示例 | 返回与说明 |
|---|---|---|
| `/api/v1/start` | `{}` | 触发后台初始化录音与识别（`started`、`already`）；设备就绪情况通过 `state.status` 观察 |
| `/api/v1/pause`、`/api/v1/resume` | `{}` | 暂停或恢复录音与识别（仅在运行或暂停态有效），返回 `paused` |
| `/api/v1/save` | `{"on": true}` | 切换录音与逐字稿保存开关；开课前只保存偏好，不立即创建空白 WAV |
| `/api/v1/llm` | `{"on": true}` | 开关自动概念解释（要求当前服务商已配置可用密钥） |
| `/api/v1/settings` | `{"provider": "glm", "base_url": "...", "model": "...", "api_key": "", "on": true}` | 保存服务商配置与自动解释开关；`api_key` 留空会保留原有密钥，两家配置各自独立保存 |
| `/api/v1/settings/test` | 同 `/settings` 的候选字段 | 返回 `job_id`；在不保存配置的前提下测试连通性 |
| `/api/v1/review` | `{"line_id": 12}`（可选 `line_id`、`card_id`、`title`） | 创建或关联待复习条目；省略位置时自动标记当前最新段落或正在识别的内容 |
| `/api/v1/review/update` | `{"id": "...", "done": true}`（可选 `title`） | 更新疑问的掌握状态或标题 |
| `/api/v1/ask` | `{"review_id": "...", "question": "..."}` | 返回 `job_id`；基于原句上下文向 AI 助教追问，答案完成后写入对应 `review.messages` |
| `/api/v1/finish` | `{"summarize": true}`（默认 `true`） | 返回 `job_id`；停止采集、等待尾句定稿、保存原文并按需触发课后报告（进程不退出，可继续复习追问） |
| `/api/v1/shutdown` | `{"summarize": true}`（默认 `true`） | 返回 `job_id`；阻止新的写操作、等待已受理任务与自动解释完成、落盘后退出进程 |

> 服务商仅支持 `glm` 与 `deepseek`。接口地址与模型名称应读取 `/api/v1/settings` 返回的 `profiles`，不要在前端硬编码或擅自改写默认端点；读取设置时仅返回 `has_key`，密钥输入框应留空并用占位文案提示用户。

### 5.2 转写编辑、合并与随堂笔记

在课堂结束（`/finish` 或 `STOP` 置位）之前，支持实时修改与笔记操作；课堂结束后相关写接口统一返回 `409 lesson_closed`。支持在请求体中附带 `session_id`，用于防止跨课堂误写。

| 路径 | 请求体 | 成功返回 | 常见错误 |
|---|---|---|---|
| `/api/v1/line/update` | `{"line_id": 12, "text": "...", "lock": true}` | `{line}` | `400 empty_text` / `text_too_long`、`404 line_not_found`、`409 lesson_closed` |
| `/api/v1/line/merge` | `{"line_ids": [12, 13]}` | `{line, removed_lines: [13]}` | `409 not_adjacent` / `line_provisional` / `lesson_closed` |
| `/api/v1/line/undo` | `{"line_id": 12}` | `{line}` | `409 nothing_to_undo` / `lesson_closed` |
| `/api/v1/note` | `{"line_id": 12, "text": "...", "position": "after"}` | `{note}` | `400 empty_note`（`line_id` 可省略或传 `null` 表示整节课笔记） |
| `/api/v1/note/update` | `{"id": "n_...", "text": "..."}` | `{note}` | `404 note_not_found` |
| `/api/v1/note/delete` | `{"id": "n_..."}` | `{removed: true}` | `404 note_not_found` |

关键语义：
- **人工修改锁定**：编辑或合并后的段落默认 `locked = true`，第二遍识别（Qwen3-ASR）在队列中或结束后都不会再覆盖该行文本；`first_pass_text` 会保留首次识别原文以便对照。
- **连续合并与引用迁移**：`/line/merge` 要求两行在 `lines` 数组中位置相邻且均已完成二遍校对（`provisional == false`）。合并后保留前一段的 `id` 与时间戳，自动去除段首段尾 ≥4 字的重叠文本，并把卡片主引用、`occurrences`、复习项以及笔记锚点全部重定向到前一段；最多保留最近 10 次人工编辑/合并历史供 `/line/undo` 撤销文字修改（撤销合并仅恢复文字，不重新拆回两段）。

### 5.3 课后报告（`/api/v1/report`）

- **请求体**：`{"regenerate": false, "file": "20261022-120000"}`，返回 `{job_id}`。省略 `file` 表示生成当前课堂报告；传入 `file` 时只读取 `sessions/<file>.json` 中的完整 `lines`、`notes` 与 `reviews`（后端能力标识见 `/api/v1/settings` 的 `report_archive: true`）。
- **并发复用与分段**：同一目标（同一 `file` 或同为当前课堂）若已在生成中，重复请求（含 `regenerate: true`）会复用同一个 `job_id`；不同目标相互独立。长课堂会按每段约 5500 字符切分并最多 3 路并行调用模型，任务进度通过 `/api/v1/jobs` 的 `progress: {done, total}` 实时暴露（`GET /api/v1/report` 本身不携带 `progress`）。
- **失败保护与历史留存**：分段出错、返回非法 JSON 或时间戳无法对齐时整体判定为失败，绝不写入半份报告；重新生成成功时，旧版本报告会保留在课堂 JSON 的 `report_history` 中，失败则保留原有 `markdown` 并将 `status` 设为 `error`。

### 5.4 多课堂合并（`/api/v1/sessions/merge`）

- **请求体**：`{"files": ["<stem1>", "<stem2>", ...]}`，返回 `{"file": "<新stem>"}`。`files` 须包含至少 2 个互不相同且符合 `[0-9-]+` 的历史课堂 stem。若其中包含当前进程**正在进行中**的课堂，返回 `409 lesson_not_finished`。
- **非破坏拼接**：合并只新建 `sessions/<新微秒时间戳stem>.json`，所有原始会话文件保持不变。行按 `started_at` 升序（同分钟按文件名决胜）拼接并重编 `1..N` 的 `id`，时间戳做累计偏移以保持全局单调递增，卡片按归一化术语去重合并，笔记与复习项按映射表重绑新行号。
- **嵌套合并与录音回放**：每行附带 `source`（音频区间附带 `source_session`），即使对合并后的课堂再次合并，来源依然指向最内层的真实原始课堂。合并课堂本身不复制生成新的 WAV 文件，回放时由后端根据 `source_session` 回到原课堂目录定位录音；若原录音已被删除，对应区间不再提供 `url`，但不影响文字阅读与报告生成。

---

## 6. 结束课堂与安全退出语义

- 调用 `/api/v1/finish` 后，应用仍保持运行，用户可继续追问、标记复习或导出笔记；由于云端总结或报告生成与收尾解耦，判断报告是否成功需观察 `state.summary_status` 或 `report.status`，不能仅看 `finish` 任务完成。
- 退出应用必须调用 `/api/v1/shutdown`，并等待 `stdout` 输出 `stopped` 事件及进程正常退出，切勿刚拿到 `job_id` 就强杀进程（关闭 HTTP 服务时最后一次 `/jobs` 轮询可能已经连不上）。
- 默认 ASR 收尾等待上限为 `20` 秒（可通过 `--asr-stop-timeout` 调整）；网络追问、测试连接或自动解释线程可能需要更长时间，原生端应展示「正在保存并退出…」，避免设置几秒超时就强行终止 Python 进程。
- 若 `/shutdown` 因超时或保存失败而报错，可通过 `GET /health` 的 `shutdown_error` 查看原因，并在排除问题后使用**新的** `Idempotency-Key` 再次发起 `/shutdown`（此时后端已处于 `closing` 状态，其他写操作会返回 `409`）。
- 收到 `SIGTERM` / `SIGINT` 或检测到 `--parent-pid` 消失时，后端同样会自动走完保存退出流程。

---

## 7. 旧版网页入口兼容说明

旧版 `/state`、`/settings`、`/start` 等无版本前缀接口及 `static/index.html` 仍然保留，可按原有方式继续工作；但请勿在同一时间同时运行 `companion.py --gui` 和 `native_backend.py` 来录制同一节课，两个进程各自持有独立状态与录音句柄，无法共享实时课堂。
