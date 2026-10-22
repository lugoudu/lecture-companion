#!/usr/bin/env bash
# Isolated native integration checks; no microphone, user data, or cloud calls.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TMP_CHECK="$(mktemp -d -t lecture-native-check)"
trap 'rm -rf "$TMP_CHECK"' EXIT
sources=()
for file in "$ROOT"/native/Sources/LectureCompanionNative/*.swift; do
  [[ "$(basename "$file")" == LectureCompanionApp.swift ]] || sources+=("$file")
done
swiftc -parse-as-library -swift-version 6 -module-cache-path "$TMP_CHECK/cache" \
  -o "$TMP_CHECK/probe" "$ROOT/native/Tests/IntegrationProbe.swift" "${sources[@]}"
LC_MODE=demo LC_ROOT="$ROOT" "$TMP_CHECK/probe"
cd "$ROOT"
node tests/test_reading_bridge.cjs
