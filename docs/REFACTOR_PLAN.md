# 课堂伴侣：原生 Liquid Glass 重构分工与实施计划

日期：2026-10-21。目标：电脑端、默认浅色与白色阅读底色；导航/操作使用真实系统 Liquid Glass。保留联网能力、GLM Coding 套餐和可选 DeepSeek，沿用课堂数据。

## 1. 决策与边界

推荐结构：SwiftUI/AppKit 原生窗口与操作控件 → 版本化本机 HTTP API → Python 后端；WKWebView 仅负责复杂阅读内容。

- Codex：后端进程入口、状态同步、任务与退出、数据兼容、回归测试、API 契约和集成审查。
- DeepSeek harness / ZCode：macOS 原生项目、窗口/工具栏/设置、WKWebView 阅读适配、前端状态合并、打包与系统交互。
- 第一阶段不重写 ASR、模型请求逻辑或学习算法，不添加手机适配，不迁移 Keychain，不做 App Store 分发。
- 每个后端进程对应一节课堂；下一节课由原生端结束旧后端后启动新进程。历史数据不受进程重启影响。
- 原生前端完成前保留当前 pywebview 启动入口。原生版先使用独立 App 名称/入口验证，不直接覆盖可用旧版。

苹果建议把 Liquid Glass 用于导航和操作层，阅读内容不应整块玻璃化。优先使用系统组件，必要的自定义效果才使用 glassEffect / NSGlassEffectView；多个自定义效果按适用情况使用 GlassEffectContainer。

参考：
- https://developer.apple.com/documentation/technologyoverviews/adopting-liquid-glass
- https://developer.apple.com/design/human-interface-guidelines/materials
- https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views

## 2. 文件归属，避免互相覆盖

| 所属 | 文件/目录 | 规则 |
|---|---|---|
| Codex | companion.py、native_backend.py、learning.py、tests/test_*backend.py、tests/test_learning.py、scripts/后端测试脚本 | 前端作者不直接改这些文件；需要新能力先提出接口变更 |
| DeepSeek / ZCode | 新建 native/，新增/调整 static/ 阅读页面，原生构建脚本 | 不删除旧版页面，不重写后端数据结构 |
| 共享契约 | docs/NATIVE_BACKEND_API.md、docs/native-backend.openapi.json | 本轮 API v1 已提供；变更需同步文档、测试和客户端 |
| 用户数据 | config.json、sessions/、recordings/、notes/、models/ | 不作为代码提交，不用演示数据覆盖 |

## 3. 交付顺序

### A：后端可供接入（本轮由 Codex 执行）

1. 新增 native_backend.py：启动时保持 idle，端口由系统分配，stdout 发出 JSON ready 通知。
2. API v1：状态分页/增量、设置、课堂控制、复习、追问、任务状态、历史记录、导出和退出。
3. 原有 HTTP 页面/API 兼容；新客户端使用 /api/v1 路由。
4. 分开 finish 与 shutdown：前者保留进程继续复习，后者等待转写、任务、保存和资源释放后退出。
5. 提供 demo，无麦克风、无模型依赖、无云模型消费；测试全部用临时数据。
6. 固定 API 文档、协作任务书、自动化测试和真实文件转写验证结果。

### B：原生最小闭环（DeepSeek / ZCode）

1. 建立原生 macOS App，使用最新适用 SDK；默认浅色、白底阅读，不制作手机界面。
2. Process 拉起后端、解析 ready、持续读取 stdout/stderr、连接 health。
3. 做原生导航、开始/暂停/继续/结束按钮和状态显示。
4. 实现唯一状态存储与增量合并，连接 WKWebView 阅读页面。
5. demo 跑通开始 → 转写/卡片 → 标疑问 → 结束 → 导出 → 退出。

验收后才能进入下一阶段。原型能显示玻璃不代表已完成录音/退出联调。

### C：完整功能与系统行为（DeepSeek / ZCode，Codex 复核）

1. 原生设置：GLM Coding / 普通 API 地址预设、DeepSeek、自定义模型、密钥留空保留、连接测试。
2. 历史课堂、复习、追问、回看原句、字体大小、停止自动跟随/回到最新。
3. 导出使用原生保存对话框；文本选择、复制、中文输入法、快捷键与焦点行为正常。
4. 区分关闭窗口、结束一节课、退出 App；不要在课堂收尾时直接 terminate/kill Python。
5. 真实 .app 下验证麦克风权限和 Python 子进程归属；这部分无法仅靠无界面测试确认。

### D：合并与交付（Codex + 用户验收）

- 相同音频/模型/窗口尺寸对照测试；录音不重复、尾句不丢、历史文件兼容。
- 运行 90–120 分钟课堂测试，观察整个进程组内存、CPU、GPU/能耗和滚动卡顿。
- 检查降低透明度、减少动态效果、提高对比度、窗口缩放、外接显示器。
- 前端完成后在真实 App 中测试 GLM 和 DeepSeek 少量连接请求，不重复长文消耗套餐。
- 更新启动入口之前保留旧 App 和源文件备份，记录原生构建与恢复步骤。

## 4. 工作量与当前剩余任务

以下是单名熟悉 macOS/Python 开发者的有效工时估算，不是本次代理运行时间。

| 工作 | 估计 |
|---|---:|
| 后端准备、接口、生命周期和测试 | 12–20 小时；本轮主要交付范围 |
| 原生窗口、控件、进程客户端和状态存储 | 8–12 小时 |
| 阅读适配、设置、复习、历史、导出 | 8–12 小时 |
| 真机权限、退出行为、长课和视觉联调 | 6–10 小时 |

整体仍按约 5–8 人日安排，难点会集中在原生与网页焦点、麦克风权限和退出语义。AI 能减少代码编写时间，不能取消真实 App 和整节课验证。后端已完成的部分不应让另一位代理重复实现。

## 5. 性能判断

- 取消大块 CSS backdrop blur 可减少合成工作，但新原生玻璃仍有 GPU 成本。
- 混合结构仍有 WKWebView 和 Python，不承诺内存更小；统计必须覆盖所有子进程。
- ASR 速度和 LLM 延迟不会因改主题直接提高。
- 新增量 API 避免每次重发完整转写；只有前端采用它并停用旧轮询，才会获得收益。
- 卡片/复习发生 revision 变化时目前整组返回；仍非逐实体增量。前端使用稳定 ID 更新，不应整体销毁阅读 DOM。
- 完整课堂 JSON 的磁盘持久化仍是全量快照；本轮未把它重写成数据库或追加日志。

## 6. 不可混淆的完成状态

本轮后端交付不代表原生 UI 完成。原生视觉、WKWebView 桥接、macOS App 麦克风权限、90–120 分钟真实运行和最终打包，仍需在 B–D 阶段验证。
