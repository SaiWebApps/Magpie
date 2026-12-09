#!/usr/bin/env bash
# Builds signed Magpie.app (with embedded Safari Web Extension when Xcode is
# available) + Magpie.dmg with Hardened Runtime on every nested binary. When
# NOTARIZE=1, submits to Apple Notary, staples, and verifies Gatekeeper.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENTITLEMENTS="$ROOT/desktop/src-tauri/Entitlements.plist"
SERVER_DIR="$ROOT/build/server/magpie-server"
DMG_DIR="$ROOT/desktop/src-tauri/target/release/bundle/dmg"
APP_BUILT="$ROOT/desktop/src-tauri/target/release/bundle/macos/Magpie.app"
SAFARI_APPEX="$ROOT/build/safari/Magpie Extension.appex"

NOTARIZE="${NOTARIZE:-0}"

if [[ -f "$ROOT/.env.release" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env.release"
  set +a
fi

SIGN_ID="${APPLE_SIGNING_IDENTITY:-Apple Development: Sairam Krishnan (35DKB6MH85)}"

if [[ "$NOTARIZE" == "1" ]]; then
  if [[ "$SIGN_ID" != Developer\ ID\ Application:* ]]; then
    echo "ERROR: make release requires a 'Developer ID Application' certificate in APPLE_SIGNING_IDENTITY." >&2
    echo "       Copy .env.release.example to .env.release and set APPLE_SIGNING_IDENTITY + notary credentials." >&2
    exit 1
  fi
  has_api_key=0
  has_apple_id=0
  [[ -n "${APPLE_API_KEY:-}" && -n "${APPLE_API_ISSUER:-}" && -n "${APPLE_API_KEY_PATH:-}" ]] && has_api_key=1
  [[ -n "${APPLE_ID:-}" && -n "${APPLE_PASSWORD:-}" && -n "${APPLE_TEAM_ID:-}" ]] && has_apple_id=1
  if [[ "$has_api_key" -eq 0 && "$has_apple_id" -eq 0 ]]; then
    echo "ERROR: Set App Store Connect API key (APPLE_API_KEY, APPLE_API_ISSUER, APPLE_API_KEY_PATH)" >&2
    echo "       or Apple ID credentials (APPLE_ID, APPLE_PASSWORD, APPLE_TEAM_ID) in .env.release." >&2
    exit 1
  fi
fi

echo "==> Signing nested PyInstaller binaries with Hardened Runtime ($SIGN_ID)..."
while IFS= read -r -d '' bin; do
  if file -b "$bin" | grep -q "Mach-O"; then
    codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$SIGN_ID" "$bin"
  fi
done < <(find "$SERVER_DIR" -type f \( -name '*.so' -o -name '*.dylib' -o -perm -111 \) -print0)

if command -v xcodebuild >/dev/null 2>&1 && [[ -f "$ROOT/build/extension/manifest.json" ]]; then
  APPLE_SIGNING_IDENTITY="$SIGN_ID" bash "$ROOT/scripts/build_safari_extension.sh"
fi

echo "==> Building Magpie.app..."
export APPLE_SIGNING_IDENTITY="$SIGN_ID"
TAURI_EXTRA=()
if [[ -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  if [[ -f "$HOME/.tauri/magpie.key" ]]; then
    export TAURI_SIGNING_PRIVATE_KEY="$HOME/.tauri/magpie.key"
    export TAURI_SIGNING_PRIVATE_KEY_PASSWORD="${TAURI_SIGNING_PRIVATE_KEY_PASSWORD:-}"
  elif [[ "$NOTARIZE" != "1" ]]; then
    TAURI_EXTRA=(--config '{"bundle":{"createUpdaterArtifacts":false}}')
  fi
fi
cd "$ROOT/desktop"
npm install --no-audit --no-fund --silent
npx tauri build --bundles app "${TAURI_EXTRA[@]}"

if [[ -d "$SAFARI_APPEX" ]]; then
  echo "==> Embedding Safari Web Extension into Magpie.app/Contents/PlugIns/..."
  mkdir -p "$APP_BUILT/Contents/PlugIns"
  rm -rf "$APP_BUILT/Contents/PlugIns/Magpie Extension.appex"
  cp -R "$SAFARI_APPEX" "$APP_BUILT/Contents/PlugIns/Magpie Extension.appex"
  codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$SIGN_ID" "$APP_BUILT"
fi

echo "==> Verifying code signature on Magpie.app..."
codesign --verify --deep --strict "$APP_BUILT"

echo "==> Packaging Magpie.dmg..."
mkdir -p "$DMG_DIR"
ARCH="$(uname -m)"
DMG_FILE="$DMG_DIR/Magpie_0.1.0_${ARCH}.dmg"
STAGING="$(mktemp -d)"
trap 'rm -rf "$STAGING"' EXIT
cp -R "$APP_BUILT" "$STAGING/Magpie.app"
ln -s /Applications "$STAGING/Applications"
rm -f "$DMG_FILE"
hdiutil create -volname "Magpie" -srcfolder "$STAGING" -ov -format UDZO "$DMG_FILE" >/dev/null
codesign --force --timestamp --sign "$SIGN_ID" "$DMG_FILE"

if [[ "$NOTARIZE" == "1" ]]; then
  echo "==> Submitting Magpie.dmg to Apple Notary..."
  if [[ -n "${APPLE_API_KEY:-}" ]]; then
    xcrun notarytool submit "$DMG_FILE" --key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY" --issuer "$APPLE_API_ISSUER" --wait
  else
    xcrun notarytool submit "$DMG_FILE" --apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$APPLE_TEAM_ID" --wait
  fi
  xcrun stapler staple "$DMG_FILE"
  xcrun stapler validate "$DMG_FILE"
  spctl --assess --type execute --verbose "$APP_BUILT"
  echo "RELEASE READY (notarized & stapled): $DMG_FILE"
else
  echo "DMG READY (locally signed with Safari extension, not notarized): $DMG_FILE"
fi
