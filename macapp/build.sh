#!/usr/bin/env bash
# Builds "Magic Hands.app" (universal: Apple silicon and Intel), signs it ad hoc and zips it.
set -euo pipefail
cd "$(dirname "$0")"
rm -rf build
APP="build/Magic Hands.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
clang -O2 -Wall -Werror -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 -o "$APP/Contents/MacOS/MagicHands" launcher.c
python3 icon.py build/AppIcon.iconset
mv build/AppIcon.iconset/preview.png build/icon_preview.png
iconutil -c icns build/AppIcon.iconset -o "$APP/Contents/Resources/AppIcon.icns"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Magic Hands</string>
  <key>CFBundleDisplayName</key><string>Magic Hands</string>
  <key>CFBundleIdentifier</key><string>com.magichands.agent</string>
  <key>CFBundleExecutable</key><string>MagicHands</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
codesign --force --sign - --identifier com.magichands.agent "$APP"
codesign --verify --strict --verbose=2 "$APP"
lipo -info "$APP/Contents/MacOS/MagicHands"
(cd build && ditto -c -k --keepParent "Magic Hands.app" MagicHands-mac.zip)
shasum -a 256 build/MagicHands-mac.zip
