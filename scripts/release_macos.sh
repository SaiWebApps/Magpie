#!/usr/bin/env bash
# Builds signed Magpie.app + Magpie.dmg (with Hardened Runtime on every nested
# PyInstaller binary), and when NOTARIZE=1 submits to Apple Notary, staples,
# and verifies Gatekeeper assessment.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENTITLEMENTS="$ROOT/desktop/src-tauri/Entitlements.plist"
SERVER_DIR="$ROOT/build/server/magpie-server"
DMG_DIR="$ROOT/desktop/src-tauri/target/release/bundle/dmg"
APP_BUILT="$ROOT/desktop/src-tauri/target/release/bundle/macos/Magpie.app"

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

echo "==> Building Magpie.app and Magpie.dmg..."
export APPLE_SIGNING_IDENTITY="$SIGN_ID"
cd "$ROOT/desktop"
npm install --no-audit --no-fund --silent
npx tauri build --bundles app,dmg

DMG_FILE="$(ls -t "$DMG_DIR"/*.dmg | head -n 1)"
if [[ -z "$DMG_FILE" || ! -f "$DMG_FILE" ]]; then
  echo "ERROR: No .dmg found in $DMG_DIR" >&2
  exit 1
fi

echo "==> Verifying code signature on Magpie.app..."
codesign --verify --deep --strict "$APP_BUILT"

if [[ "$NOTARIZE" == "1" ]]; then
  echo "==> Validating notarization staple & Gatekeeper assessment..."
  xcrun stapler validate "$DMG_FILE"
  spctl --assess --type execute --verbose "$APP_BUILT"
  echo "RELEASE READY (notarized & stapled): $DMG_FILE"
else
  echo "DMG READY (locally signed, not notarized): $DMG_FILE"
fi
