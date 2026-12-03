#!/usr/bin/env bash
# Rebuild the optional, universal App Intent companion with full Xcode.
set -euo pipefail
root="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
build="$(mktemp -d)"
trap 'rm -rf -- "$build"' EXIT
xcodebuild -project "$root/macos/CaelusShortcuts.xcodeproj" -scheme 'Caelus Shortcuts' \
  -configuration Release -destination 'generic/platform=macOS' -derivedDataPath "$build" \
  'ARCHS=arm64 x86_64' build
bundle="$root/static/launchers/Caelus Shortcuts.app"
/usr/bin/ditto "$build/Build/Products/Release/Caelus Shortcuts.app" "$bundle"
/usr/bin/codesign --force --sign - --identifier weather.caelus.Caelus.shortcuts "$bundle"
/usr/bin/codesign --verify --strict "$bundle"
