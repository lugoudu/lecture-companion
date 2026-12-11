# 课堂伴侣（Lecture Companion）

面向高校听课场景的本地实时辅助工具，尤其适合跟进机器学习、人工智能等术语密集的课程。应用把麦克风或音频流在本地转写成逐字稿，实时匹配课程词典并按需调用大模型解释难点概念；课中可以随时标记疑问、修改转写和记笔记，课后还能回放对应录音、针对原句连续追问，并生成结构化的课后报告。

目前项目采用 **macOS 原生桌面端（SwiftUI / AppKit）+ 本地 Python 后端 + WKWebView 阅读/报告页** 的架构，同时保留了旧版网页入口（支持浏览器与 iPad 同局域网同屏查看）。

## 主要功能

- **本地语音转写**：默认支持两遍识别模式（`two_pass`）——先用 SenseVoice 快速输出实时预览，自然停顿后再由 Qwen3-ASR 校正同一段落的文本、标点与专业术语；在缺少对应模型或配置为 `streaming` 时，自动使用 sherpa-onnx（Zipformer / Paraformer）流式识别。
- **概念卡片与词典匹配**：内置 157 个机器学习与强化学习核心概念（支持中英文别名及常见误听别名），并支持按需调用 GLM 或 DeepSeek 对课堂新出现的难点做通俗解释。
- **转写编辑与随堂笔记**：听课过程中或暂停时都可以直接编辑转写文本、将切碎的相邻段落连续合并、或多次撤销修改；手动修改后的段落会被锁定，不会被第二遍校正覆盖。转写流中还支持随时插入与段落关联的随堂笔记或整节课笔记。
- **逐句录音回放**：保存录音时自动记录每段转写的样本起止位置，暂停或历史查看时点击段落即可直接回放对应的那一段音频；同时支持旧课堂录音的近似时间定位与整节录音播放。
- **疑问标记、追问与复习**：听到没懂的地方点击「标记疑问」，系统会连同当前原句和上下文一并收入「待复习」列表。之后可以随时就原句向 AI 助教连续追问（提供“更简单一点”“举个例子”“解释公式”“联系前文”或自由提问），并勾选掌握状态。
- **课后报告与多课堂合并**：结束课堂后可自动或手动生成带知识点分段归纳、术语表和可跳转时间戳的 Markdown 课后报告；历史课堂支持重新生成报告、按时间顺序将多节连堂课合并为一节课、重命名、导出笔记，以及直接在 Finder 中定位录音文件。

## 快速开始

### 1. 准备 Python 运行环境与基础模型

在仓库根目录执行安装脚本，会自动创建 `.venv`、安装 `requirements.txt` 中的基础依赖，并下载流式中文英文识别模型（约 557 MB，仅首次需要）：

```sh
bash setup.sh
```

> 说明：如果想使用默认配置中的两遍识别（`asr_mode: "two_pass"`，SenseVoice + Silero VAD + Qwen3-ASR），需要另行准备对应的本地模型路径与 MLX Python 环境；若本地未配置这些模型，系统会在初始化时自动回退到流式识别路径（详见 [两遍转写说明](docs/TWO_PASS_ASR_2026-10-21.md)）。

### 2. 配置 AI 服务（可选）

如果只需要本地转写与内置词典匹配，不配置 API Key 也可以正常使用。如需开启自动概念解释、追问助教和课后报告生成：

- 将 `config.example.json` 复制为 `config.json`（也可直接在原生应用的「设置」窗口 `⌘,` 中图形化填写）。
- 目前支持 **GLM**（默认兼容 Coding 套餐接口 `https://open.bigmodel.cn/api/coding/paas/v4`）与 **DeepSeek**（默认 `https://api.deepseek.com`）。两家的地址、模型与密钥各自独立保存，修改时密钥留空会保留原有配置。
- `config.json` 包含本机配置与个人密钥，已被 `.gitignore` 忽略，请勿提交到版本库。

### 3. 运行应用

**方式 A：构建并运行 macOS 原生应用（推荐）**

原生端需要 macOS 26 及 Swift 6.2 工具链，详细构建与调试方式可参阅 [原生端说明](native/README.md)：

```sh
python3 scripts/dev.py build
open "native/.build/课堂伴侣 Native Preview.app"
```

如果只是想无麦克风、无本地模型、无云端扣费地体验完整流程或验证界面，请使用演示模式启动：

```sh
LC_MODE=demo "native/.build/课堂伴侣 Native Preview.app/Contents/MacOS/LectureCompanion"
```

**方式 B：使用旧版网页或命令行模式**

如需在浏览器中打开，或通过局域网让 iPad 同屏查看，可以直接启动 `companion.py`，详见 [旧版网页与命令行说明](docs/LEGACY_WEB.md)：

```sh
source .venv/bin/activate
python companion.py
# 启动后在浏览器访问 http://127.0.0.1:8765
```

## 目录结构

| 路径 | 说明 |
|---|---|
| `native/` | macOS 原生应用源码（SwiftPM 工程、`AppModel` 状态管理、`ReadingWebView`、`ReportWebView`、设置与历史视图等） |
| `static/reading/` | 嵌在原生 `WKWebView` 中的双栏阅读页与课后报告页（纯静态 HTML/CSS/JS，不自行轮询后端） |
| `native_backend.py` | 面向原生端的本地 HTTP 服务（API v1），负责生命周期握手、增量状态同步、异步任务与安全退出 |
| `companion.py` | 核心转写调度、录音切片、状态存储与旧版网页服务入口 |
| `asr_two_pass.py` | 两遍识别管线（Silero VAD 分段、SenseVoice 实时预览、Qwen3-ASR 后台改写与降级逻辑） |
| `learning.py`、`reporting.py` | AI 服务配置与调用、概念提取、追问对话以及长课堂分段生成课后报告 |
| `transcript_tools.py`、`recording_access.py` | 转写编辑/合并/撤销、随堂笔记管理、多课堂合并与只读录音 Range 服务 |
| `glossary.json`、`hotwords.txt` | 内置 157 条课程词典及流式引擎热词表 |
| `scripts/` | 日常检查、原生构建、冒烟测试、热词同步、孤儿录音清理等工具脚本 |
| `tests/`、`native/Tests/` | Python 单元测试、Node 桥接/渲染测试与 Swift 集成探针 |
| `docs/` | API 契约、桥接协议、开发协作规范与各阶段设计文档 |

> 运行期产生的 `models/`、`recordings/`、`sessions/`、`notes/`、`logs/` 与构建产物均留在本地目录中并由 `.gitignore` 排除，不会进入 Git 仓库。清理未归档的孤立录音文件可使用只读预览命令 `python3 scripts/prune_orphans.py`。

## 日常开发与检查

项目把常用检查命令收敛在 `scripts/dev.py` 中（测试过程中会自动屏蔽真实 ASR 开关，且使用临时数据目录，不会影响个人课堂记录）：

```sh
python3 scripts/dev.py status        # 查看当前 Git 状态、worktree 与任务清单
python3 scripts/dev.py check         # 运行 Python 单测、JS 语法检查、桥接/渲染测试与 demo 后端冒烟
python3 scripts/dev.py native-check  # 编译并运行 Swift 集成探针与 WebKit 桥接测试
python3 scripts/dev.py build         # Release 编译并组装到 native/.build/（不覆盖 ~/Applications 中的日用版本）
python3 scripts/gen_hotwords.py      # 修改 glossary.json 后同步 hotwords.txt（加 --check 仅检查是否一致）
```

注意事项：
- Demo 模式和自动化测试只能验证流程、接口与界面交互，不能替代真实麦克风采集、真实语音识别准确率以及云端模型调用的实机验收。
- 如需多分支并行开发，请先阅读 [协作规则](AGENTS.md) 与 [开发与协作流程](docs/DEVELOPMENT.md)，并使用 `python3 scripts/dev.py worktree <任务ID> <角色>` 在相邻目录创建隔离的 worktree。

## 文档索引

- [macOS 原生端构建与调试指南](native/README.md)
- [本地后端 API v1 接口文档](docs/NATIVE_BACKEND_API.md)（另附 [OpenAPI Schema](docs/native-backend.openapi.json)）
- [WebKit 阅读与报告页桥接协议](docs/READING_BRIDGE.md)
- [开发、测试与多端协作流程](docs/DEVELOPMENT.md)
- [旧版网页与命令行使用说明](docs/LEGACY_WEB.md)
- [待办规划与未来分发方案](docs/FEATURE_BACKLOG.md)

## 开源许可

本项目采用 [MIT 许可证](LICENSE)。
