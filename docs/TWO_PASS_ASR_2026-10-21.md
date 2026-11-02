# 两遍转写与启动提示调整 · 2026-10-21

## 交付内容

- 移除左下角常驻“后端已连接”；正常启动仅显示“正在准备课堂…”。连接异常仍显示可操作的错误和重试入口。
- 保持白底、原生标准按钮与现有桌面布局，没有新增胶囊或移动端适配。
- 启用 SenseVoice 即时预览、自然停顿后 Qwen3-ASR 修订同一行。录音采集由原有音频源持续完成，第二遍在独立进程中运行。
- 第一遍每约 1.2 音频秒更新正在识别的文字；自然停顿形成暂定行，第二遍改写该行的正文，保留行 ID 和时间戳。
- 现有增量 API 增加 updated_lines；Swift 合并、原生阅读页和旧网页均支持同 ID 改写，不再把修订误当重复数据忽略。
- 修订前的原文保存在课堂 JSON 的 first_pass_text 字段；词典匹配和 AI 学习输入在该行定稿后执行，复习项的原句同步更新。
- 最多缓存两个待校正音频段；第二遍繁忙、超时、崩溃或返回空文本时保留首遍。SenseVoice/VAD 模型缺失则回到原有 Zipformer/Paraformer 路径（2026-10-25 更新：仅 Qwen 二遍环境缺失或损坏时，改为降级为 SenseVoice 单遍继续，不再整体回退流式引擎，原因写入启动提示）。
- 暂停时提交当前音频段，恢复后重置 VAD 时间线；结束和退出等待已提交修订收尾，随后清理子进程及临时音频。

## 为什么接入

对同一批项目测试音频 sample.wav、pauses.wav、lecture_sim.wav 做了本机比较。以下是观察到的样例改善，不是标准测试集准确率结论：

| 当前引擎输出 | 两遍法最终输出 |
|---|---|
| 与训练 | 预训练 |
| scaling low | scaling law |
| test times scaling | test time scaling |
| 负 / 均衡损失（跨段缺字） | 负载均衡损失 |

自然分段后，Qwen3-ASR 处理约 25–27 秒语音用时约 1.0 秒；短句真实速度回放中，暂定行提交到最终行约 0.17–0.23 秒。耗时不等同于从说话结束计算的总延迟，后者还包括 VAD 停顿判断和界面轮询。

优势是样例中的专业术语、标点与段落完整性；代价是同时驻留两个模型、额外 CPU/GPU 工作、临时音频和进程管理开销。本轮没有测量整节课耗电或提供内存增幅百分比，也没有证明对所有音质均优于现有引擎。自然停顿检测最长语音约 25 秒后会强制分段，持续无停顿讲话仍可能在边界损失上下文。

## 配置与回退

本机 config.json 设置 asr_mode 为 two_pass，其他模型服务、密钥和录音保存设置保持不变。模型复用现有目录：

- `~/Library/Application Support/录音工坊/models/sense-voice`
- `~/Library/Application Support/录音工坊/models/vad/silero_vad.onnx`
- `~/Library/Application Support/录音工坊/models/qwen3-asr-mlx-8bit`
- Qwen 的 Python 环境：`~/ZCodeProject/ZCode Test/recording-studio/.venv-mlx/bin/python3`

没有下载模型或修改录音工坊。Qwen 子进程设置离线环境变量。需要换机器时，可配置 asr_models_dir 和 asr_refine_python；仅回退识别模式时，将 asr_mode 改为 streaming 并重启课堂伴侣。SenseVoice/VAD 模型缺失或不可用时，初始化会自动回退原有流式引擎；仅 Qwen 二遍环境缺失时降级为 SenseVoice 单遍（2026-10-25 更新）。

## 已知限制：热词仅作用于流式引擎（2026-10-25 增补）

`hotwords.txt` 只在 `asr_mode=streaming`（或两遍法初始化失败回退流式）时由 `companion.make_recognizer` 加载做热词偏置；两遍法的 SenseVoice 离线识别与 Qwen 二遍改写均不读取热词文件。也就是说 `asr_mode=two_pass` 下热词完全不参与识别。

透明化处理：当项目根目录存在 `hotwords.txt` 且运行两遍模式时，启动提示（STATE.note）会追加「两遍模式未加载热词文件（热词仅作用于流式引擎）」。改词典后请运行 `python3 scripts/gen_hotwords.py` 保持 `hotwords.txt` 与 `glossary.json` 同步（该文件只对流式路径有意义）。

## VAD 切段参数可配置与防细碎（2026-11-02 增补，LC-009）

两遍法此前把 Silero VAD 四个切段参数硬编码，其中「静音 ≥ 0.4 秒即切段」是转写段落细碎的主因：中文讲课的换气停顿（约 0.3–0.5 秒）普遍超过 0.4 秒，每次换气都产生独立段落（实测 2026-10-28 转写有 61 条 ≤12 字碎行，两遍法上线前的场次仅 1 条）。config.json 里的 `min_commit_chars` / `max_seg_sec` 只作用于流式路径，对两遍法无效。

现四个参数接入 config.json（`asr_two_pass.parse_vad_params`，非法值直接报错、不悄悄回退引擎），默认值与允许范围：

| 配置键 | 默认 | 范围 | 作用 |
|---|---|---|---|
| `asr_vad_threshold` | 0.5 | 0.01–0.99 | 语音/静音判定概率阈值 |
| `asr_vad_silence_sec` | **0.8**（原 0.4） | 0.2–3.0 | 静音达到该时长才切段 |
| `asr_vad_min_speech_sec` | 0.3 | 0.1–2.0 | 短于该时长的语音段被丢弃 |
| `asr_vad_max_speech_sec` | 25 | 5–30 | 连续语音达到该时长强制切段（上限 30 呼应 30s 预览缓冲/60s VAD 缓冲） |

配套调整：二遍 Qwen 校正超时从 8s 放宽到 15s——段落变长后 8s 更易被误判超时，而一次超时会关闭 refiner 使整节课降级单遍。每次开课实际生效的参数写入课堂 JSON 的 `vad` 字段（由 STATE 落盘），便于事后分析各节课的切分行为。

代价与验证状态：0.8s 默认值会小幅增加成行延迟（原本 0.4s 静音断点的段落约晚 0.4s 定稿）、二遍校正延迟相应增大；段落更长也会增加预览解码的重复开销（预览仍是每 1.2 音频秒一次）。该默认值未经真实课堂 A/B 验证；若下节课仍偏碎可调至 1.0–1.2，偏迟钝可回调 0.6。

## 安装前验证记录

- Python 47 项测试通过，包括 3 项使用真实本地模型的暂停恢复、句中停止、强制结束 Qwen 后保留初稿测试。
- 原生集成程序通过：同 ID 修订、会话重置、卡片追问、历史只读、保存开关及安全重启。
- 网页桥接测试通过：修订替换同一行，不重复添加，不影响历史只读。
- Swift 构建通过；GUI 检查确认常驻后台连接标签已移除，工具栏保持标准圆形按钮。
- 真实本机 API 全链路通过：两遍识别 → 复习 → 结束 → 导出 → 历史 → 安全退出。
- 故障注入曾发现 Qwen 退出后关闭管道会再次抛 BrokenPipeError；已修复并通过真实故障复测。
- 未调用云端、未开启麦克风，使用现有测试 WAV 与临时课堂目录。

按照用户最新要求：完成安装即停止，不做安装后核验，后续由用户安排 DS。

## 给 DS 的建议核验项

1. 从正常应用入口启动，确认无“后端连接”闪屏和常驻标签，按钮尺寸正常。
2. 正常麦克风上课：观察首遍预览、句末同一行校正，无重复行、闪回或滚动跳动。
3. 暂停/恢复、句中结束、新课堂和退出；特别检查尾句、旧会话修订和子进程清理。
4. 长课堂期间观察识别延迟、CPU/GPU、内存和耗电；验证第二遍故障时首遍仍能继续。
5. 校正前标记疑问，随后核对复习原句、导出和历史记录是否一致。
6. 本机 ASR 故障/缺少模型时是否按预期回退；GLM/DeepSeek 的解释和追问仍应独立工作。

## 路径

- 安装入口：`/Users/wangnan/Applications/课堂伴侣 Native Preview.app`
- 源码：`/Users/wangnan/ZCodeProject/lecture-companion/asr_two_pass.py`
- 安装前源码备份：`/Users/wangnan/Documents/Codex/2026-10-20/ni/work/pre-two-pass`
- 对比结果：`/Users/wangnan/Documents/Codex/2026-10-20/ni/outputs/asr-engine-comparison.json`
- 真实同 ID 修订记录：`/Users/wangnan/Documents/Codex/2026-10-20/ni/outputs/two-pass-real-run.json`
- API 全链路结果：`/Users/wangnan/Documents/Codex/2026-10-20/ni/outputs/two-pass-backend-smoke.json`
