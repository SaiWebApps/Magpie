#!/usr/bin/env bash
# Converts build/extension (MV3) into a native macOS Safari Web Extension
# (.appex) ready to embed inside Magpie.app/Contents/PlugIns/.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EXT_SRC="$ROOT/build/extension"
SAFARI_DIR="$ROOT/build/safari"
OUT_APPEX="$SAFARI_DIR/Magpie Extension.appex"
SIGN_ID="${APPLE_SIGNING_IDENTITY:-Apple Development: Sairam Krishnan (35DKB6MH85)}"

if [[ ! -f "$EXT_SRC/manifest.json" ]]; then
  echo "ERROR: $EXT_SRC/manifest.json not found. Run 'make extension' first." >&2
  exit 1
fi

if ! command -v xcodebuild >/dev/null 2>&1; then
  echo "ERROR: Xcode is required to build the Safari Web Extension." >&2
  exit 1
fi

rm -rf "$SAFARI_DIR"
mkdir -p "$SAFARI_DIR"

echo "==> Generating Safari Web Extension project from build/extension..."
xcrun safari-web-extension-converter \
  --macos-only \
  --no-open \
  --no-prompt \
  --force \
  --project-location "$SAFARI_DIR" \
  --app-name "Magpie" \
  --bundle-identifier "com.magpie.library" \
  "$EXT_SRC" >/dev/null

echo "==> Building 'Magpie Extension.appex' with xcodebuild..."
xcodebuild \
  -project "$SAFARI_DIR/Magpie/Magpie.xcodeproj" \
  -target "Magpie Extension" \
  -configuration Release \
  CONFIGURATION_BUILD_DIR="$SAFARI_DIR/out" \
  CODE_SIGN_IDENTITY="" \
  CODE_SIGNING_REQUIRED=NO \
  CODE_SIGNING_ALLOWED=NO \
  ONLY_ACTIVE_ARCH=NO \
  build >/dev/null

cp -R "$SAFARI_DIR/out/Magpie Extension.appex" "$OUT_APPEX"

echo "==> Signing Safari Web Extension with Hardened Runtime ($SIGN_ID)..."
codesign --force --deep --options runtime --timestamp --sign "$SIGN_ID" "$OUT_APPEX"
codesign --verify --deep --strict "$OUT_APPEX"

echo "Built & signed Safari Web Extension: $OUT_APPEX"
