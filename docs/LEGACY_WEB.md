# 旧版网页与命令行模式说明

除了 macOS 原生应用之外，仓库仍然保留了基于 `companion.py` 和 `static/index.html` 的旧版网页入口。如果你需要在浏览器里打开、在局域网内用 iPad 同屏看概念卡片，或者通过命令行直接跑通本地音频文件测试，可以使用这一入口。

## 启动方式

### 1. 浏览器 / 局域网同屏模式

先激活安装好的 Python 虚拟环境，再启动服务：

```sh
source .venv/bin/activate
python companion.py
```

默认监听在 `http://127.0.0.1:8765`；如需让同局域网的 iPad 或其他设备访问，可以显式指定监听地址（例如 `--host 0.0.0.0 --port 8765`）。

### 2. 旧版桌面打包壳（pywebview）

`make_app.sh` 可以打包旧版的「课堂伴侣.app」（基于 `pywebview` 包装 `companion.py --gui`）：

```sh
bash make_app.sh
```

它直接复用项目目录下的 `.venv`、模型和词典，并安装到 `~/Applications/课堂伴侣.app`。如果需要同时保留并体验新的原生液态玻璃预览版，请使用 `native/` 下的构建脚本（`课堂伴侣 Native Preview.app`），两者互不覆盖。

### 3. 命令行文件回放模式

适合调试识别效果或离线跑测音频，默认不启动网页服务（加上 `--serve` 可同时开网页，`--throttle` 可按接近真实语速回放）：

```sh
python companion.py --source file --file fixtures/sample.wav --no-llm
```

如果麦克风在 `sounddevice` 下遇到兼容性问题，可以切换为 ffmpeg 采集后端：

```sh
python companion.py --list-ffmpeg-devices
python companion.py --capture ffmpeg --ffmpeg-device 0
```

## 与原生版的差异及注意事项

1. **状态同步方式不同**：旧版网页通过定时轮询 `/state` 全量刷新数据，而新版原生端使用 `/api/v1/state` 增量协议并由 Swift 侧统一托管状态。
2. **功能范围差异**：双栏阅读页中的转写编辑、段落合并、随堂笔记、逐句音频回放、多课堂合并以及独立课后报告页面均属于新版 `native/` 与 `static/reading/` 能力，旧版 `static/index.html` 仅维护原有基础听课、卡片展示、标记疑问和笔记导出功能。
3. **禁止双端同录**：请不要同时运行 `companion.py` 与 `native_backend.py` 来录制同一节课。两者各自独立占用麦克风与写入会话目录，不能共享同一节实时课堂。

## 共用数据目录与 AI 服务配置

旧版网页与原生版共用同一套本地配置文件和数据格式（除非通过 `--data-dir` 隔离）：

- **配置文件**：`config.json`（支持在网页设置面板或配置文件中切换 GLM 与 DeepSeek；GLM 默认兼容 Coding 套餐接口 `https://open.bigmodel.cn/api/coding/paas/v4`，DeepSeek 默认地址 `https://api.deepseek.com`、默认模型 `deepseek-flash`）。
- **录音与逐字稿**：`recordings/lecture-<会话>-part001.wav` 与 `recordings/transcript-<会话>.md`。中途关闭再重新打开「保存」会自动切分新的 `part` 文件，不会覆盖已有录音。
- **课堂快照与笔记**：`sessions/<会话>.json` 与 `notes/notes-<会话>.md`。结束课堂时会先完整保存转写原文与疑问记录，再请求云端总结；即使云端总结失败，所有本地记录依然会安全保留。
