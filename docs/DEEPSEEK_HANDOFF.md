# 给 DeepSeek harness / ZCode 的执行任务书

请在 `/Users/wangnan/ZCodeProject/lecture-companion` 接续实现“课堂伴侣”的原生 macOS 界面。后端已由 Codex 完成一轮准备，请先阅读 `docs/REFACTOR_PLAN.md`、`docs/NATIVE_BACKEND_API.md` 和 `docs/NATIVE_BACKEND_VALIDATION.md`。

## 用户要求

只优先支持电脑端。默认浅色主题，白色阅读底色，简洁排版；取消知识卡片左侧装饰细彩条、大面积彩色渐变和重阴影。允许联网，保留 GLM Coding 套餐设计，支持可选 DeepSeek。目标是真正的苹果 Liquid Glass，不是 CSS 模糊仿制。

## 已有后端，避免重复实现

- `native_backend.py` 独立服务，手动开始课堂，自动分配本机端口，stdout ready/stopped 协议。
- `/api/v1/state` 增量状态、分页、会话重置；`/api/v1/status` 轻量状态。
- 课堂控制、设置、连接测试、复习、追问、历史、Markdown 导出、异步任务、幂等请求和可靠退出。
- `--demo` 固定演示数据，不使用麦克风，不请求云模型。
- GLM/DeepSeek 配置仍在 Python 侧管理，不在 Swift 里再写另一份云调用逻辑。
- `--data-dir` 默认原项目；不要自动迁移或清空用户数据。

## 你的代码范围

主要新增 `native/` 下的 SwiftUI/AppKit 项目，新增/调整 `static/` 阅读适配页，以及原生构建脚本。不要修改 companion.py、native_backend.py、learning.py 与后端测试。需要新接口时记录清楚需求，由 Codex 接续处理。

保留当前 `make_app.sh` 与旧 App 的可用启动方式。原生版先使用独立名称构建，例如“课堂伴侣 Native Preview”；验证后再切换正式入口。不要提交/打包 config.json、私人笔记、录音、会话、API Key 或 Python 虚拟环境。

## 第一里程碑：原生界面最小闭环

1. 使用 SwiftUI/AppKit 标准窗口、工具栏、菜单与控件；在适用位置使用系统 Liquid Glass。不要将 WKWebView 整个页面再包进玻璃容器。
2. 原生端使用 Process 启动 `.venv/bin/python -u native_backend.py --port 0 --demo --parent-pid <App PID>`。采用参数数组；读取 ready 后才连接，不硬编码端口。
3. 为 stdout 和 stderr 分别设置持续读取，按行解析 JSON，处理拆包/多行、启动错误和进程异常退出；不要在主线程阻塞等待。
4. 一个 Native App 只拥有一个后端实例和一个状态同步任务。验证 `/health` 的 service/api_version/session_id。前端后端断开时不要自动创建多个录音进程。
5. 原生工具栏提供开始/暂停/继续/结束、录音状态和计时。结束课堂对应 /finish；退出 App 对应 /shutdown，等待 stopped 与 Process 结束。
6. 增量状态正确合并：reset 清空、lines 按 id 追加、cards/reviews 的 null=未改变、数组=完整更新、has_more 追平。网络重试使用同一个 Idempotency-Key；新操作使用新 key。
7. 新增阅读适配页面：复用已有知识卡片、转写和复习逻辑，白底清晰。去掉网页中与原生重复的顶部导航和工具栏，停用旧定时 /state 轮询。
8. 原生状态传给网页时安全序列化；网页发送标记/定位/追问意图给原生。保留文本选择、滚动位置、展开状态、字体大小和自动跟随行为。
9. 演示模式跑通：开始 → 三段转写/卡片 → 标疑问 → 固定演示追问 → 结束 → 导出 → 保存退出。

交付第一里程碑后先提供：代码位置、构建/运行命令、真实运行截图、原生系统 API 使用位置、已测项和未完成项。不要只交 mockup，不要用 CSS 截图证明“原生完成”。

## 第二里程碑：真实课堂可用

- 原生设置读取后端 profiles；保留 GLM Coding 预设与普通接口区别、DeepSeek、自定义模型、留空保留密钥、连接测试。密钥不输出日志、不回填明文。
- 按 API 文档接入历史记录、复习掌握状态、追问、原句定位与 Markdown 导出。
- 启用真实后端，验证“打开应用不会录音，点击开始才采集”。
- 在实际 .app 身份下核查 NSMicrophoneUsageDescription、权限申请、Python 子进程采集权限，以及 App 重启后权限是否正常。遇到权限问题先诊断，不偷偷切换到浏览器录音。
- 验证输入法、复制、快捷键、焦点、窗口缩放与外接显示器。只做桌面端，不细化手机适配。
- /shutdown 失败时显示可理解的保存状态和重试操作；不要几秒超时后直接杀 Python。新课通过完整退出旧后端后启动新进程实现。
- 标准控件响应系统减少动态效果、降低透明度和提高对比度设置；白色内容区不依赖玻璃透明度保证可读性。

## 验证与交付

先跑后端回归：

```sh
cd /Users/wangnan/ZCodeProject/lecture-companion
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/smoke_native_backend.py
```

原生 UI 另外验证 demo 和真实课堂。性能测量包括 Native App、WKWebView 子进程与 Python 后端总量；不要只截主进程内存。保留 90–120 分钟课堂验证为交付项。

请将交付说明写到 `native/IMPLEMENTATION_REPORT.md`：变更文件、实际原生 API、运行截图、后端接口使用、测试、限制、回退方式。不要宣称未经验证的耗电或速度改善。

苹果官方参考：
- https://developer.apple.com/documentation/technologyoverviews/adopting-liquid-glass
- https://developer.apple.com/design/human-interface-guidelines/materials
- https://developer.apple.com/documentation/swiftui/applying-liquid-glass-to-custom-views
- https://developer.apple.com/documentation/appkit/nsglasseffectview


## P0 补充：阅读页资源目录已由后端支持

后端 1.0.1 提供 `/reading/` → `static/reading/` 的完整目录树路由。请将入口放在 `static/reading/index.html`、脚本放在同目录、KaTeX 放在 `static/reading/katex/`，WKWebView 加载 `ready.base_url + "/reading/"`。使用相对资源引用；不要请求根路径 `/bridge.js` 或 `/katex/...`。后端不需要逐个登记字体。重启旧后端进程加载这次路由修改后即可接入。详细映射见 NATIVE_BACKEND_API.md 最后一节。
