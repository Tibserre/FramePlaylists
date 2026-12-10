#!/bin/zsh
# Construit macos/dist/Frame Playlists.app : py2app, puis Sparkle.framework, puis signature ad hoc.
set -euo pipefail
cd "${0:A:h}"

SPARKLE=2.10.1
SPARKLE_SHA=1a856d2a9edb8e628de88121d7be04cf0e2167f8641650b78fca00b14244cf27
if [[ ! -d vendor/Sparkle/Sparkle.framework ]]; then
  mkdir -p vendor/Sparkle
  curl -sSL -o vendor/Sparkle.tar.xz "https://github.com/sparkle-project/Sparkle/releases/download/$SPARKLE/Sparkle-$SPARKLE.tar.xz"
  echo "$SPARKLE_SHA  vendor/Sparkle.tar.xz" | shasum -a 256 -c -
  tar -xf vendor/Sparkle.tar.xz -C vendor/Sparkle
fi

rm -rf build dist
uv run --project .. python setup.py py2app >build.log 2>&1 || { tail -30 build.log; exit 1; }
APP="dist/Frame Playlists.app"
mkdir -p "$APP/Contents/Frameworks"
ditto vendor/Sparkle/Sparkle.framework "$APP/Contents/Frameworks/Sparkle.framework"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"
echo "OK : macos/$APP ($(defaults read "$PWD/$APP/Contents/Info" CFBundleShortVersionString))"
