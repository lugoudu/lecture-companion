#!/usr/bin/env bash
# lecture-companion 一键安装：Python 依赖 + 中英流式识别模型（约 560MB，一次性）
set -euo pipefail
cd "$(dirname "$0")"

# 挑可用的 Python（优先较新版本）
PY=python3
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null; then PY="$c"; break; fi
done

if [ ! -d .venv ]; then
  "$PY" -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
echo "✅ Python 依赖安装完成（$("$PY" --version)）"

MODEL=sherpa-onnx-x-asr-960ms-streaming-zipformer-transducer-zh-en-punct-2026-06-05
if [ -f "models/$MODEL/tokens.txt" ]; then
  echo "✅ 模型已存在：models/$MODEL"
else
  URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$MODEL.tar.bz2"
  echo "⬇️  下载识别模型（约 557MB，来自 sherpa-onnx 官方发布，只需一次）……"
  curl -L --fail --retry 3 --progress-bar -o "/tmp/$MODEL.tar.bz2" "$URL"
  tar -xjf "/tmp/$MODEL.tar.bz2" -C /tmp
  mkdir -p models
  rm -rf "models/$MODEL"
  mv "/tmp/$MODEL" "models/$MODEL"
  rm -f "/tmp/$MODEL.tar.bz2"
  echo "✅ 模型就绪：models/$MODEL"
fi

echo
echo "全部完成。上课时运行："
echo "  source .venv/bin/activate && python companion.py"
echo "然后浏览器打开 http://127.0.0.1:8765"
