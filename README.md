# 课堂伴侣 · Native Preview

当前主线是 **SwiftUI/AppKit 外壳 + 本机 Python 后端 + WKWebView 阅读页**。
本机转写与录音保存，按需调用 GLM / DeepSeek 解释；原生预览版仍在迭代。

## 日常开发

```sh
cd ~/ZCodeProject/lecture-companion
python3 scripts/dev.py status        # 代码、worktree、任务状态
python3 scripts/dev.py check         # Python + JS + demo 后端验证
python3 scripts/dev.py native-check  # Swift / WebKit 桥接集成
python3 scripts/dev.py build         # 编译预览版，不覆盖已安装 App
python3 scripts/gen_hotwords.py      # 改 glossary.json 后同步 hotwords.txt（--check 仅报告漂移）
```

构建产物：`native/.build/课堂伴侣 Native Preview.app`。
默认启动是真实模式；测试启动请明确使用 `LC_MODE=demo`。不要在测试中使用真实课堂数据。
真实录音、ASR、云端调用需要单独验收，不能由 demo 通过推断。

## 项目导航

| 位置 | 用途 | 默认负责人 |
|---|---|---|
| `native/Sources/LectureCompanionNative/` | 原生窗口、生命周期、后端客户端、WebKit 通信 | native |
| `static/reading/` | 原生应用内的双栏阅读、编辑和音频回放视图 | reading |
| `native_backend.py`、`companion.py` 等根目录 Python 模块 | 本地 API、ASR、课堂状态与持久化 | backend |
| `tests/`、`native/Tests/` | 自动验证 | 修改者 + reviewer |
| `scripts/` | 构建、检查、worktree 命令 | integration |
| `docs/` | 接口、设计决策、历史交付记录 | 契约双方 |
| `docs/tasks.json` | 当前任务状态；主目录协调者单写 | integration |
| `static/index.html`、`static/app.*` | 旧版网页入口，保留兼容 | legacy |

模型、录音、笔记、会话、缓存和构建产物留在原位置，但被 Git 忽略。
`config.json` 含本机配置与可能的密钥，绝不能提交。`config.example.json` 是无凭据空配置，用于 demo 起步。
VS Code 兼容编辑器会隐藏缓存并从搜索中排除运行数据；ZCode 的文件树是否采用该设置取决于客户端支持。

## 多 agent 协作

先读 [AGENTS.md](AGENTS.md) 和 [开发流程](docs/DEVELOPMENT.md)。
在统一任务 ID 下，通过 `agent_mail` 交接；每个 agent 使用自己的分支与 worktree。

```sh
python3 scripts/dev.py worktree LC-002 backend
python3 scripts/dev.py worktree LC-003 reading
```

新目录位于相邻的 `lecture-companion-worktrees/`。
只共享用于执行的 Python 环境；不复制密钥、课堂数据或模型。
消息服务不会自动唤醒空闲 agent；当前阶段由协调者安排接续和验收。

## 文档入口

- [原生构建和调试](native/README.md)
- [本地后端 API](docs/NATIVE_BACKEND_API.md) / [OpenAPI](docs/native-backend.openapi.json)
- [WebKit 阅读桥接协议](docs/READING_BRIDGE.md)
- [开发、协作与验收流程](docs/DEVELOPMENT.md)
- [旧版网页使用说明](docs/LEGACY_WEB.md)
- [历史功能清单](docs/FEATURE_BACKLOG.md)（现状以代码、验证和 tasks.json 为准）

2026-10-22 建立首个本地 Git 基线：`baseline/native-preview-2026-10-22`。
尚未配置远程仓库，Git 保护不等于异机备份。
