#!/usr/bin/env bash
# 把 lecture-companion 打包成 macOS 桌面应用「课堂伴侣.app」
# .app 只是启动壳：复用项目目录里的 venv、模型与词典，双击即用。
# 首次运行会弹麦克风授权（NSMicrophoneUsageDescription），点一次「允许」永久生效。
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APP_NAME="课堂伴侣"
BUNDLE_ID="com.wangnan.lecture-companion"
APP_ROOT="$DIR/${APP_NAME}.app"

# 图标：不存在则先从 logo-source.png 生成
if [ ! -f "$DIR/icons/AppIcon.icns" ]; then
  bash "$DIR/make_icon.sh"
fi

mkdir -p "$APP_ROOT/Contents/MacOS" "$APP_ROOT/Contents/Resources" "$DIR/logs"
cp "$DIR/icons/AppIcon.icns" "$APP_ROOT/Contents/Resources/AppIcon.icns"

cat > "$APP_ROOT/Contents/MacOS/lecture-companion" <<EOF
#!/bin/bash
DIR="$DIR"
cd "\$DIR" || exit 1
mkdir -p "\$DIR/logs"
exec "\$DIR/.venv/bin/python" "\$DIR/companion.py" --gui >> "\$DIR/logs/app.log" 2>&1
EOF
chmod +x "$APP_ROOT/Contents/MacOS/lecture-companion"

cat > "$APP_ROOT/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>              <string>${APP_NAME}</string>
    <key>CFBundleDisplayName</key>       <string>${APP_NAME}</string>
    <key>CFBundleIdentifier</key>        <string>${BUNDLE_ID}</string>
    <key>CFBundleExecutable</key>        <string>lecture-companion</string>
    <key>CFBundleIconFile</key>          <string>AppIcon</string>
    <key>CFBundlePackageType</key>       <string>APPL</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>LSMinimumSystemVersion</key>    <string>11.0</string>
    <key>NSHighResolutionCapable</key>   <true/>
    <key>NSMicrophoneUsageDescription</key>
    <string>课堂伴侣需要使用麦克风，实时转写课堂讲解并生成学习笔记。</string>
</dict>
</plist>
EOF

# 安装到 ~/Applications（用户级应用目录，免管理员权限）
mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/${APP_NAME}.app"
cp -R "$APP_ROOT" "$HOME/Applications/"

echo "✅ 已构建：$APP_ROOT"
echo "✅ 已安装：$HOME/Applications/${APP_NAME}.app"
echo
echo "使用：在「应用程序/访达 → 个人」里双击「课堂伴侣」，或聚焦搜索（Cmd+Space）输入「课堂伴侣」。"
echo "首次启动若弹出麦克风授权 → 点「允许」；窗口关闭即收尾生成笔记。"
