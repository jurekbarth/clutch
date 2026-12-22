#!/bin/bash
# Builds dist/Clutch.app and dist/Clutch.dmg (Apple silicon).
#
#   scripts/build_clutch_dmg.sh            signed ad hoc: runs here, Gatekeeper blocks it elsewhere
#   scripts/build_clutch_dmg.sh --release  Developer ID signature, notarized and stapled app and DMG
#
# A release needs a "Developer ID Application" certificate in the keychain, and an App Store Connect
# API key given by three settings. They are read from the environment, else
# from APPLE_CONNECT_ENV_FILE (default: .env.local in this checkout), and are never printed:
#   APPLE_CONNECT_KEY_PATH   the .p8 file
#   APPLE_CONNECT_KEY_ID
#   APPLE_CONNECT_ISSUER_ID
# It also needs the key that signs updates, in the keychain of the Mac that makes releases:
#   macos-app/.build/artifacts/sparkle/Sparkle/bin/generate_keys --account dev.clutch.app
# RELEASE_NOTES.md must describe this version. The update window shows it.
# Publish both dist/Clutch.dmg and dist/appcast.xml with the GitHub release v<version>. Installed
# copies read appcast.xml from the latest release to find updates.
# Optional:
#   APPLE_TEAM_ID         team whose certificate is used, if the keychain has several
#   APPLE_SIGN_IDENTITY   a specific identity. Without --release this signs but does not notarize
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
DIST="$ROOT/dist"
APP="$DIST/Clutch.app"
DMG="$DIST/Clutch.dmg"
TEAM="${APPLE_TEAM_ID:-}"
IDENTITY="${APPLE_SIGN_IDENTITY:-}"
RELEASE=0
RELEASES_URL="https://github.com/jurekbarth/clutch/releases"
SPARKLE="$ROOT/macos-app/.build/artifacts/sparkle/Sparkle"
UPDATE_ACCOUNT="dev.clutch.app"
UPDATE_KEY="EWO3leabYzEE25F0Z5Vjydt1cYobrrPQ6g8WJQKKw9c="

step() { printf '\n==> %s\n' "$*"; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }

[[ "$(uname -m)" == arm64 ]] || fail "Clutch builds on Apple silicon only."
command -v uv >/dev/null || fail "uv is missing. Install it with: brew install uv"
command -v swift >/dev/null || fail "Swift is missing. Install Xcode or its command line tools."

case "${1:-}" in
    "") ;;
    --release) RELEASE=1 ;;
    *) fail "unknown argument: $1" ;;
esac

if [[ "$RELEASE" == 1 ]]; then
    # Everything a release needs is checked before the build starts.
    if [[ -z "$IDENTITY" ]]; then
        IDENTITY="$(security find-identity -v -p codesigning \
            | awk -v team="${TEAM:+($TEAM)}" '/"Developer ID Application:/ && (team == "" || index($0, team)) { print $2; exit }')"
    fi
    [[ -n "$IDENTITY" && "$IDENTITY" != "-" ]] || fail "No Developer ID Application certificate${TEAM:+ for team $TEAM} in the keychain."
    ENV_FILE="${APPLE_CONNECT_ENV_FILE:-$ROOT/.env.local}"
    for name in APPLE_CONNECT_KEY_PATH APPLE_CONNECT_KEY_ID APPLE_CONNECT_ISSUER_ID; do
        value="${!name:-}"
        if [[ -z "$value" && -f "$ENV_FILE" ]]; then
            # Read literally instead of sourcing the file, and take nothing but these three names.
            value="$(sed -nE "s/^[[:space:]]*(export[[:space:]]+)?$name=[[:space:]]*(.*[^[:space:]])[[:space:]]*\$/\2/p" "$ENV_FILE" | tail -1)"
            value="${value#[\"\']}"
            value="${value%[\"\']}"
        fi
        [[ -n "$value" ]] || fail "$name is not set in the environment or in $ENV_FILE."
        printf -v "$name" '%s' "$value"
    done
    [[ "$APPLE_CONNECT_KEY_PATH" != "~/"* ]] || APPLE_CONNECT_KEY_PATH="$HOME/${APPLE_CONNECT_KEY_PATH:2}"
    [[ -f "$APPLE_CONNECT_KEY_PATH" ]] || fail "The file named by APPLE_CONNECT_KEY_PATH does not exist."
    swift package --package-path "$ROOT/macos-app" resolve >/dev/null 2>&1 || true
    [[ "$("$SPARKLE/bin/generate_keys" --account "$UPDATE_ACCOUNT" -p 2>/dev/null)" == "$UPDATE_KEY" ]] \
        || fail "The key that signs updates ($UPDATE_ACCOUNT) is not in this keychain. Installed copies would refuse the update."
fi
IDENTITY="${IDENTITY:--}"

# Sends a file to Apple and waits. Shows Apple's log if the answer is not "Accepted".
notarize() {
    local NOTARY=(--key "$APPLE_CONNECT_KEY_PATH" --key-id "$APPLE_CONNECT_KEY_ID" --issuer "$APPLE_CONNECT_ISSUER_ID")
    local log="$BUILD/notarize-$(basename "$1").log" id status
    step "Notarizing $(basename "$1") (Apple usually takes a few minutes)"
    xcrun notarytool submit "$1" "${NOTARY[@]}" --wait >"$log" 2>&1 || true
    id="$(sed -nE 's/^[[:space:]]*id:[[:space:]]*([0-9a-fA-F-]+).*/\1/p' "$log" | head -1)"
    status="$(sed -nE 's/^[[:space:]]*status:[[:space:]]*(.*)$/\1/p' "$log" | tail -1)"
    if [[ "$status" != Accepted ]]; then
        [[ -z "$id" ]] || xcrun notarytool log "$id" "${NOTARY[@]}" || true
        fail "Apple did not accept $(basename "$1"): ${status:-no answer, see $log}"
    fi
    echo "accepted: $id"
}

rm -rf "$BUILD" "$APP" "$DMG" "$DIST/appcast.xml"
mkdir -p "$BUILD" "$DIST"

step "Freezing the engine"
cd "$ROOT/engine"
uv sync --frozen --quiet
VERSION="$(uv run --frozen python -c 'import clutch_engine; print(clutch_engine.__version__)')"
uv run --frozen pyinstaller "$ROOT/packaging/clutch-engine.spec" \
    --noconfirm --log-level WARN --workpath "$BUILD/pyinstaller" --distpath "$BUILD/engine"

step "Building the menu bar app"
cd "$ROOT/macos-app"
swift build -c release --arch arm64
BIN="$(swift build -c release --arch arm64 --show-bin-path)"

step "Assembling Clutch.app $VERSION"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN/Clutch" "$BIN/clutch-mcp" "$APP/Contents/MacOS/"
# SwiftPM records the deployment target (14.0) as the SDK version. macOS then runs the app in a
# compatibility mode that draws the menu bar panel wrongly, so record the SDK that was really used.
SDK="$(xcrun --sdk macosx --show-sdk-version)"
for binary in Clutch clutch-mcp; do
    vtool -set-build-version macos 14.0 "$SDK" -replace -output "$APP/Contents/MacOS/$binary" "$APP/Contents/MacOS/$binary" 2>/dev/null
    vtool -show-build "$APP/Contents/MacOS/$binary" | grep -q "sdk $SDK" || fail "$binary does not record SDK $SDK"
done
mkdir -p "$APP/Contents/Frameworks"
ditto "$SPARKLE/Sparkle.xcframework/macos-arm64_x86_64/Sparkle.framework" "$APP/Contents/Frameworks/Sparkle.framework"
ditto "$BUILD/engine/clutch-engine" "$APP/Contents/Resources/engine"
cp "$ROOT/packaging/Info.plist" "$APP/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$VERSION" "$APP/Contents/Info.plist"  # what the updater compares
if [[ "$RELEASE" == 1 ]]; then
    plutil -insert SUFeedURL -string "$RELEASES_URL/latest/download/appcast.xml" "$APP/Contents/Info.plist"
    plutil -insert SUPublicEDKey -string "$UPDATE_KEY" "$APP/Contents/Info.plist"
    plutil -insert SUEnableAutomaticChecks -bool true "$APP/Contents/Info.plist"
    plutil -insert SUScheduledCheckInterval -integer 86400 "$APP/Contents/Info.plist"
fi
swift "$ROOT/packaging/make_icon.swift" "$BUILD/Clutch.iconset"
iconutil -c icns "$BUILD/Clutch.iconset" -o "$APP/Contents/Resources/Clutch.icns"

step "Signing ($([[ "$IDENTITY" == "-" ]] && echo "ad hoc" || echo "$IDENTITY"))"
SIGN=(codesign --force --options runtime --sign "$IDENTITY")
[[ "$IDENTITY" == "-" ]] || SIGN+=(--timestamp)
# Inside out: libraries first, then programs, then the bundle that seals them.
while IFS= read -r -d '' file; do
    case "$(file -b "$file")" in
        *Mach-O*executable*) "${SIGN[@]}" --entitlements "$ROOT/packaging/engine.entitlements" "$file" 2>/dev/null ;;
        *Mach-O*) "${SIGN[@]}" "$file" 2>/dev/null ;;
    esac || fail "could not sign $file"
done < <(find "$APP/Contents/Resources/engine" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) -print0)
"${SIGN[@]}" --identifier dev.clutch.app.mcp "$APP/Contents/MacOS/clutch-mcp"
FRAMEWORK="$APP/Contents/Frameworks/Sparkle.framework"
for nested in XPCServices/Downloader.xpc XPCServices/Installer.xpc Updater.app Autoupdate; do
    "${SIGN[@]}" --preserve-metadata=entitlements "$FRAMEWORK/Versions/B/$nested" 2>/dev/null
done
"${SIGN[@]}" "$FRAMEWORK" 2>/dev/null
if [[ "$IDENTITY" == "-" ]]; then
    # Ad hoc signatures have no team, so the hardened runtime would refuse to load Sparkle.
    codesign --force --sign - "$APP"
else
    "${SIGN[@]}" "$APP"
fi
codesign --verify --deep --strict "$APP"

step "Checking the packaged MCP server"
CLUTCH_HOME="$BUILD/verify-home" "$ROOT/engine/.venv/bin/python" "$ROOT/scripts/verify_mcp.py" "$APP/Contents/MacOS/clutch-mcp"

if [[ "$RELEASE" == 1 ]]; then
    # The app gets its own ticket, so it opens offline after being copied out of the DMG.
    ditto -c -k --keepParent "$APP" "$BUILD/Clutch.app.zip"
    notarize "$BUILD/Clutch.app.zip"
    xcrun stapler staple -q "$APP"
    spctl -a -t exec -vv "$APP"
fi

step "Creating Clutch.dmg"
mkdir -p "$BUILD/dmg"
ditto "$APP" "$BUILD/dmg/Clutch.app"
ln -s /Applications "$BUILD/dmg/Applications"
hdiutil create -volname Clutch -srcfolder "$BUILD/dmg" -fs HFS+ -format ULFO -ov -quiet "$DMG"

[[ "$IDENTITY" == "-" ]] || codesign --force --timestamp --sign "$IDENTITY" "$DMG"
if [[ "$RELEASE" == 1 ]]; then
    notarize "$DMG"
    xcrun stapler staple -q "$DMG"
    spctl -a -t open --context context:primary-signature -vv "$DMG"
fi
hdiutil verify -quiet "$DMG"

if [[ "$RELEASE" == 1 ]]; then
    step "Writing appcast.xml"
    SIGNATURE="$("$SPARKLE/bin/sign_update" --account "$UPDATE_ACCOUNT" "$DMG")"  # edSignature and length
    cat >"$DIST/appcast.xml" <<XML
<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>Clutch</title>
    <item>
      <title>Clutch $VERSION</title>
      <pubDate>$(LC_ALL=C date -u '+%a, %d %b %Y %H:%M:%S +0000')</pubDate>
      <sparkle:version>$VERSION</sparkle:version>
      <sparkle:shortVersionString>$VERSION</sparkle:shortVersionString>
      <sparkle:minimumSystemVersion>14.0</sparkle:minimumSystemVersion>
      <sparkle:hardwareRequirements>arm64</sparkle:hardwareRequirements>
      <description sparkle:format="markdown"><![CDATA[$(cat "$ROOT/RELEASE_NOTES.md")]]></description>
      <link>$RELEASES_URL/tag/v$VERSION</link>
      <enclosure url="$RELEASES_URL/download/v$VERSION/Clutch.dmg" $SIGNATURE type="application/octet-stream"/>
    </item>
  </channel>
</rss>
XML
    xmllint --noout "$DIST/appcast.xml"
fi

step "Done"
du -sh "$APP" "$DMG"
