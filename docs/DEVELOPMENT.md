# 开发与协作流程

## 为什么先保留当前源码位置

已安装 Native Preview 通过项目路径定位 Python 与阅读页。移动模块到新目录会牵动导入、资源定位、构建和日用 App。
第一阶段通过 Git、职责边界和统一入口建立秩序；后续包结构重构单独立项，先修改资源定位测试，再迁移。

## 一个任务如何推进

1. 协调者在 main 的 `docs/tasks.json` 登记任务 ID、验收条件和依赖，状态由 `todo` 进入 `in_progress`。
2. 从干净的 main 创建 worktree。每个任务按实际需要选择 backend / native / reading / review 角色，不为凑数量启动 agent。
3. 实际会话注册 MCP Agent Mail 身份，以任务 ID 为 thread_id，宣布范围并预约文件。
4. 接口先行：Python API 变更同步 OpenAPI 和文档；WebKit 消息变更同步 Swift 与 JS 的契约。
5. 实现、执行相应检查，在自己的分支提交。发 `ready-for-review` 消息，包含 commit、测试、限制及下一步；由协调者置 `in_review`。
6. 审查结果满足验收条件，协调者合入 main，运行与风险对应的集成检查，再置 `done` 并发交接消息。

状态权威是 main 中的 tasks.json，工作分支里的副本只是快照。由一个协调者写状态，避免三端同时改清单。
任务量增长后可以迁移到 GitHub Issues / Beads；不必现在增加第二个任务数据库。

## 检查入口与边界

| 命令 | 覆盖 | 不代表 |
|---|---|---|
| `python3 scripts/dev.py check` | Python 测试、JS 语法、阅读桥接、隔离 demo 后端 | 真实 ASR / 云调用已通过 |
| `python3 scripts/dev.py native-check` | Swift 模型、API 往返、历史隔离、阅读桥接 | 全部视觉布局已验收 |
| `python3 scripts/dev.py build` | release 编译与本地 App 组装 | 已安装覆盖或发布 |

测试默认移除 `LC_TEST_REAL_ASR` 环境变量，真实模型测试按对应测试文件说明单独运行。
原生 UI 默认连接真实模式；手动验证必须设置 `LC_MODE=demo`，并确认测试进程使用独立数据目录。
共享 `.venv` 只用于运行；依赖修改另建环境并记录依赖变化。当前 requirements.txt 不是完整跨机器锁文件。

## 录音整理与孤儿清理（scripts/prune_orphans.py）

- `python3 scripts/prune_orphans.py [--data-dir DIR]` 只读列出无 `sessions/<ts>.json` 对应的录音/转写/笔记家族：同一节课的文件按时间戳聚类（核心 wav/transcript 相邻超 5 分钟视为不同课；旧课 notes 秒级漂移在 90 秒内归入最近核心）。
- 分类：`orphan`（只有录音的族）与 `broken`（纯空壳/超短头文件，如 44 字节纯 WAV 头）为可删候选；`legacy`（有笔记或转写的旧课）默认保护，仅显示；`tracked`（有 sessions 记录）不列入。
- 删除必须 `--apply --ts <家族键>` 逐家族进行，且每个文件交互确认（答 n、EOF 或 Ctrl-C 即跳过）；无 `--apply` 时绝不删除。在档课请先在应用内删除。
- 单测见 `tests/test_prune_orphans.py`，全部使用临时目录复刻真实命名模式（同小时多课、微秒分段、空壳头文件），不触真实 recordings/notes/sessions。

## 消息服务

- 开源实现：MCP Agent Mail，固定源码版本写在服务目录的 `config/version.json`。
- 运行目录：`~/Library/Application Support/AgentCollaboration/`。
- 本机地址：`http://127.0.0.1:8765/mcp/`，带 Bearer 认证；不对局域网开放。
- macOS 登录启动项：`~/Library/LaunchAgents/local.agent-collaboration.mail.plist`。
- 认证配置、数据库与归档在服务目录，不进入业务仓库；消息归档也可能含工作内容，按本地私有资料处理。
- ZCode、Codex 与 DSH desktop 已添加 `agent_mail` 配置。已打开会话可能要重新加载 MCP 或重启客户端；不得把配置写入成功当作三端模型实际收发成功。
- 现有 ZCode `codex` MCP 保留：它用来委派独立 Codex CLI 任务，不指向某个已打开的 Codex 桌面聊天。

所有会话使用同一个 project_key：`/Users/wangnan/ZCodeProject/lecture-companion`。
注册身份后保留返回的名字和 token；不要在消息或 Git 中公开 token。首次联系使用 request_contact，由接收方 respond_contact 接受后发送。
消息正文模板：任务 ID / branch / commit / 变更范围 / 验证命令与结果 / 阻塞 / 接手者下一步。
每次开工和阶段结束检查收件箱；只有需要确认的消息才请求 ack，避免高频无内容轮询。

## 不打扰日用环境

- main 目录保留个人 config、models、recordings、sessions、notes。Git 忽略它们，不删除、不搬运。
- worktree 生成空配置，不链接个人数据。不要把 `LC_ROOT` 指回 main 来绕过隔离。
- worktree 可引用共享 `.venv`；需要真实模型验证时显式指定只读模型路径，仍用独立数据目录。
- 默认构建不加 `--install`；不覆盖 `~/Applications` 下日用应用。
- 旧交接文档是历史证据，不是实时消息总线；新进度通过 MCP 和任务状态管理。

## 恢复

源代码基线：`git show baseline/native-preview-2026-10-22`。按文件查看差异或新建恢复分支，不对有改动的目录执行 hard reset。
三端配置修改前保留 `.bak-collaboration-时间戳` 备份；恢复单项配置优于整份覆盖，避免丢失后续设置。
停止服务：`launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/local.agent-collaboration.mail.plist`。
重新启动：`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.agent-collaboration.mail.plist`。
Git 基线与服务数据库都在同一台电脑；需要异机备份/远程托管时另行安排。

## 本次验收状态（2026-10-25 核对）

- Python：83 项，80 通过、3 项真实 ASR 按约定跳过。
- JS 语法、阅读桥接、报告页渲染回归（含孤立管道行防死循环）、隔离 demo smoke：通过。
- Swift 原生集成（`dev.py native-check`）：通过（2026-10-25 复跑）；现有 Swift smoke 中有 evaluateJavaScript 异步替代建议警告，不影响编译。release 构建本轮未复跑（上一轮通过）。
- 服务健康、MCP 握手、未认证请求拒绝：通过（2026-10-22 验证，本轮未复跑）。
- 用户已批准三客户端 30 天 writer 凭据；有效至 2026-11-21 17:10:54（北京时间），默认角色仍为 reader。到期处置见下方“挂账待办”。
- 读取三端实际配置的独立 MCP 协议客户端已完成三向消息发送、收取、确认及文件预约冲突测试；预约已释放。
- 无认证、错误受众/发行者/签名及过期凭据均被拒绝（401），reader 写入被拒绝（403）。
- Codex 重启后，本聊天原生 MCP 已通过健康检查、注册 VioletBeaver 和读取收件箱。ZCode/DSH 真实模型会话仍须重新加载 MCP 后验证；协议测试不等同于模型会话联调。
- 服务有一处本地 Authlib audience 校验兼容补丁，升级前保留并复核；源代码不是未修改的上游版本。未实现空闲 agent 自动唤醒。
- 未进行真实麦克风或云端模型调用测试。

## 挂账待办（显式跟踪）

- 已安装到 `~/Applications` 的旧构建仍含报告页白屏缺陷：LC-004 修复只合入了源码，日用 App 未升级。待授权后用 `scripts/build_native.sh --install` 重建升级；升级前历史课堂报告页在旧构建中仍会白屏（见 docs/tasks.json LC-004）。
- MCP writer 凭据 2026-11-21 17:10:54（北京时间）到期：须重新签发并更新对应客户端配置，默认角色仍为 reader。
