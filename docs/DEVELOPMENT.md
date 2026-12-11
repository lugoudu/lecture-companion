# 开发与协作流程

## 1. 为什么先保留当前的扁平目录结构

已经安装的预览版应用（以及 `make_app.sh`）通过项目根目录定位 Python 模块、`static/` 页面与词典资源。如果现在贸然把根目录脚本拆进子包，会同时牵动导入路径、资源解析、构建脚本和日常使用的 App。因此当前阶段先通过 Git 分支、职责边界与统一命令行入口建立协作秩序；后续若要做包结构重构，再单独立项，先补齐资源定位测试后再迁移。

## 2. 日常检查与构建入口

日常检查统一由 `scripts/dev.py` 调度。脚本会自动剔除 `LC_TEST_REAL_ASR` 环境变量，并确保所有测试只在隔离的临时数据目录中运行，不会读取或污染真实课堂记录：

| 命令 | 覆盖范围 | 不代表的范围 |
|---|---|---|
| `python3 scripts/dev.py status` | Git 状态、worktree 列表及 `docs/tasks.json` 任务进度 | — |
| `python3 scripts/dev.py check` | Python 单元测试、JS 语法检查、阅读桥接与报告渲染测试、demo 后端冒烟 | 真实麦克风采集、真实 ASR 或云端模型调用已通过 |
| `python3 scripts/dev.py native-check` | Swift 集成探针（模型编码、API 往返、历史隔离、导航不变量）与阅读桥接测试 | 完整窗口视觉布局与交互手势已验收 |
| `python3 scripts/dev.py build` | Release 模式编译 Swift 工程并组装到 `native/.build/` | 覆盖安装 `~/Applications` 或对外发布 |

注意事项：
- 原生应用默认以真实模式启动；手动调试或做自动化验证时，请显式设置 `LC_MODE=demo`，并确认测试进程使用独立的数据目录。
- 真实模型相关的测试需要按对应测试文件内的说明单独触发运行。
- 共享 `.venv` 仅用于执行；如果任务涉及新增或修改 Python 依赖，请另建独立虚拟环境验证并同步更新依赖说明（目前的 `requirements.txt` 并非跨机器完整锁文件）。
- 修改 `glossary.json` 后，记得执行 `python3 scripts/gen_hotwords.py` 同步 `hotwords.txt`（可用 `--check` 参数仅检查是否存在漂移）。

## 3. 多分支任务推进流程

1. **任务登记**：协调者在 `main` 分支的 `docs/tasks.json` 中登记任务 ID、验收标准与依赖关系，并将状态设为 `in_progress`。
2. **创建隔离 worktree**：从干净的 `main` 创建独立工作目录（按需选用 `backend` / `native` / `reading` / `review` 角色，不为了凑角色而空转代理）：
   ```sh
   python3 scripts/dev.py worktree LC-011 backend
   ```
   新目录会创建在同级的 `lecture-companion-worktrees/` 下，自动链接共享 `.venv` 并复制无密钥的 `config.example.json` 作为 `config.json`（不复制任何个人密钥、模型或课堂数据，也不要把 `LC_ROOT` 指回主目录绕过隔离）。
3. **契约先行**：若调整 Python API，需同步更新 `docs/NATIVE_BACKEND_API.md`、`docs/native-backend.openapi.json` 及相关文档；若改动 WebKit 消息，需同步 Swift 与 JS 双方。
4. **验证与提审**：在各自任务分支提交改动并完成对应检查，通过协作消息发回 commit、测试证据、已知限制与下一步建议，由协调者审查并推进状态至 `in_review`。
5. **合入主干**：确认满足全部验收条件后由协调者合入 `main`，视改动风险复跑集成检查后将任务标记为 `done`。

> 说明：`main` 分支上的 `docs/tasks.json` 是唯一的任务状态权威，工作分支中的同名文件只是快照；请只由协调者统一维护状态，避免多端冲突。

## 4. 录音整理与孤儿文件清理（`scripts/prune_orphans.py`）

如果早期异常退出或测试遗留了没有对应 `sessions/<ts>.json` 记录的孤立录音、转写或笔记，可以使用只读清理工具排查：

```sh
# 仅只读扫描并分类展示，绝不删除任何文件
python3 scripts/prune_orphans.py [--data-dir DIR] [--json]

# 确认需要清理后，必须按家族键显式指定，并对每个文件逐一交互确认
python3 scripts/prune_orphans.py --apply --ts 20261015-101510 [--data-dir DIR]
```

脚本会按时间戳聚类同一节课的 WAV、转写和笔记（相邻核心文件间隔超过 5 分钟视为不同课，旧课笔记允许 90 秒内匹配到最近核心），并分为四类：
- `tracked`：已有 `sessions/<ts>.json` 在档记录（不会列入孤儿清单；在档课请在应用界面内删除）。
- `orphan` / `broken`：无会话记录且只有录音文件（`broken` 表示时长为 0 或不足 5 秒的空壳/坏头文件），属于可清理候选。
- `legacy`：虽然没有会话 JSON，但包含转写或笔记文字，默认受保护，仅展示提示。

## 5. 不打扰日用环境与安全回退

- **保护个人数据**：主目录中的 `config.json`、`models/`、`recordings/`、`sessions/`、`notes/` 被 Git 忽略，协作或测试期间严禁删改、搬运或提交。
- **不擅自覆盖日用 App**：日常 `python3 scripts/dev.py build` 与 `scripts/build_native.sh` 默认只产出到 `native/.build/`；只有在明确确认升级时才附加 `--install` 更新 `~/Applications/课堂伴侣 Native Preview.app`。
- **回退与备份**：遇到需要对比或回退的改动，优先按文件查看差异或从基线拉出新分支，避免对仍有未保存工作内容的目录执行 `git reset --hard`。本机消息服务或跨端配置在变更前也应保留独立备份，只做精确恢复而不是整份覆盖。
- **多端消息协作约定**：如果通过本地 MCP Agent Mail 协作，统一使用 `project_key` 为主仓路径（`docs/tasks.json` 中记录的工程标识），注册独立身份后通过 `thread_id`（即任务 ID）收发开工、变更、阻塞与交付信息，并在动手前使用文件预约声明修改范围。注意消息服务不会自动唤醒休眠中的客户端，需由协调者安排衔接与验收。
