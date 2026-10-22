#!/usr/bin/env bash
# 从 icons/logo-source.png 生成 icons/AppIcon.icns（macOS 应用图标）
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

"$DIR/.venv/bin/python" "$DIR/icons/gen_icons.py"
iconutil -c icns "$DIR/icons/AppIcon.iconset" -o "$DIR/icons/AppIcon.icns"
echo "✅ 图标已生成：$DIR/icons/AppIcon.icns"

# 同时产出 favicon（256px 圆角）与 iOS 主屏图标（180×180 不透明，系统自加圆角）
"$DIR/.venv/bin/python" - <<'PY'
import sys
sys.path.insert(0, "icons")
from PIL import Image
import gen_icons
img = Image.open(gen_icons.SRC).convert("RGBA")
side = min(img.size)
img = img.crop(((img.width-side)//2, (img.height-side)//2,
                (img.width+side)//2, (img.height+side)//2))
gen_icons.build(img, 256).save("static/favicon.png")
img.convert("RGB").resize((180, 180), Image.LANCZOS).save("static/apple-touch-icon.png")
print("✅ favicon + apple-touch-icon 已生成")
PY
