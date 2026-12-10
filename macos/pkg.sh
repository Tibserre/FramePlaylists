#!/bin/zsh
# Fabrique macos/releases/pkg/FramePlaylists-x.y.z.pkg à partir de macos/dist (lancer build.sh avant).
set -euo pipefail
cd "${0:A:h}"
APP="dist/Frame Playlists.app"
V=$(defaults read "$PWD/$APP/Contents/Info" CFBundleShortVersionString)
STAGE=$(mktemp -d)
ditto "$APP" "$STAGE/Frame Playlists.app"
# Sans ça, l'installeur « suit » une copie de l'app trouvée ailleurs sur le disque au lieu d'aller dans /Applications
pkgbuild --analyze --root "$STAGE" "$STAGE.plist" >/dev/null
plutil -replace 0.BundleIsRelocatable -bool NO "$STAGE.plist"
mkdir -p releases/pkg
pkgbuild --root "$STAGE" --component-plist "$STAGE.plist" --install-location /Applications --scripts pkg-scripts \
  --identifier io.github.tibserre.frameplaylists.pkg --version "$V" "releases/pkg/FramePlaylists-$V.pkg" >/dev/null
rm -rf "$STAGE" "$STAGE.plist"
echo "releases/pkg/FramePlaylists-$V.pkg"
