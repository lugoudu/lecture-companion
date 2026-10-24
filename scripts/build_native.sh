#!/usr/bin/env bash
# 构建原生预览版 App：SwiftPM 编译 → 组装 .app → ad-hoc 签名。
# 用法：bash scripts/build_native.sh [debug|release]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="release"
INSTALL=0
for arg in "$@"; do
  case "$arg" in
    debug|release) CONFIG="$arg" ;;
    --install) INSTALL=1 ;;
  esac
done
APP_NAME="课堂伴侣 Native Preview"
APP="$ROOT/native/.build/${APP_NAME}.app"
VERSION="0.1.$(date +%Y%m%d%H%M)"

echo "==> 编译（${CONFIG}）"
cd "$ROOT/native"
swift build -c "${CONFIG}"
BIN_DIR="$(swift build -c "${CONFIG}" --show-bin-path)"
BIN="${BIN_DIR}/LectureCompanion"
[ -x "$BIN" ] || { echo "找不到可执行文件：$BIN" >&2; exit 1; }

echo "==> 组装 .app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/LectureCompanion"
printf 'APPL????' > "$APP/Contents/PkgInfo"

sed -e "s/__VERSION__/${VERSION}/" -e "s/__BUILD__/${VERSION}/" \
    "$ROOT/native/Resources/Info.plist" > "$APP/Contents/Info.plist"

# 安装到 ~/Applications 后，App 需要知道项目在哪
/usr/libexec/PlistBuddy -c "Add :LCProjectRoot string ${ROOT}" "$APP/Contents/Info.plist" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Set :LCProjectRoot ${ROOT}" "$APP/Contents/Info.plist"

if [ -f "$ROOT/icons/AppIcon.icns" ]; then
  cp "$ROOT/icons/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
  /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string AppIcon" "$APP/Contents/Info.plist" 2>/dev/null || true
fi

echo "==> 签名（ad-hoc）"
codesign --force --sign - --timestamp=none "$APP" >/dev/null 2>&1 || {
  echo "签名失败，继续（仍可本地运行）" >&2
}

# LaunchServices 注册工具：--install 块与尾部退注册共用。
# 必须在使用前定义——脚本启用 set -u，此前定义位于 --install 块之后，
# mdfind 命中散落副本时会以 “LSREGISTER: unbound variable” 中止安装尾段。
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

if [ "${INSTALL}" -eq 1 ]; then
  echo "==> 安装到 ~/Applications（启动台可见）"
  mkdir -p "$HOME/Applications"
  # 就地覆盖：rm -rf + cp 会让 LaunchServices 丢掉这条记录，启动台里就"消失"了
  ditto "${APP}" "$HOME/Applications/${APP_NAME}.app"
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
    -f "$HOME/Applications/${APP_NAME}.app" >/dev/null 2>&1 || true
  # 构建产物退注册，避免和安装版抢同一个 bundle id（否则启动台只认其中一个）
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister \
    -u "${APP}" >/dev/null 2>&1 || true
  # 同 bundle id 的其它副本（备份、测试拷贝）会抢走启动台入口，一律退注册
  # 注意指向 Info.plist 文件本身：PlistBuddy 不能直接读 .app 包目录。
  BID=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$HOME/Applications/${APP_NAME}.app/Contents/Info.plist" 2>/dev/null || true)
  if [ -n "${BID}" ]; then
    mdfind "kMDItemCFBundleIdentifier == '${BID}'" 2>/dev/null | while IFS= read -r other; do
      case "${other}" in
        "$HOME/Applications/"*) ;;
        *) "${LSREGISTER}" -u "${other}" >/dev/null 2>&1 || true ;;
      esac
    done
  fi
  killall Dock 2>/dev/null || true
  echo "    已安装：$HOME/Applications/${APP_NAME}.app"
fi

# 构建产物不要参与 LaunchServices：它和安装版同 bundle id，
# 一旦被注册（例如直接跑过它做测试），启动台就会指向项目目录里的这一份。
"${LSREGISTER}" -u "${APP}" >/dev/null 2>&1 || true
if [ -d "$HOME/Applications/${APP_NAME}.app" ]; then
  "${LSREGISTER}" -f "$HOME/Applications/${APP_NAME}.app" >/dev/null 2>&1 || true
fi

echo "==> 完成：${APP}"
echo "    运行：open \"$APP\""
echo "    直跑（可看 stdout）：\"$APP/Contents/MacOS/LectureCompanion\""
