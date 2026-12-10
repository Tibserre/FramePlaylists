#!/bin/bash
# Installe (ou met à jour) Frame Playlists dans /Applications depuis la dernière release GitHub :
#   curl -fsSL https://raw.githubusercontent.com/Tibserre/FramePlaylists/main/install.sh | bash
# Téléchargée par curl, l'app n'est pas mise en quarantaine : pas de blocage Gatekeeper au lancement.
set -euo pipefail
REPO=Tibserre/FramePlaylists
DEST=${FRAME_PLAYLISTS_DEST:-/Applications}
[ "$(uname -m)" = arm64 ] || { echo "Désolé : le build publié est pour Mac Apple Silicon (arm64)."; exit 1; }

TAG=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest" | sed 's|.*/tag/||')
[ -n "$TAG" ] || { echo "Impossible de trouver la dernière version."; exit 1; }
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
echo "Téléchargement de Frame Playlists ${TAG#v}…"
curl -fSL --progress-bar -o "$TMP/app.zip" "https://github.com/$REPO/releases/download/$TAG/FramePlaylists-${TAG#v}.zip"
ditto -x -k "$TMP/app.zip" "$TMP"
[ -d "$TMP/Frame Playlists.app" ] || { echo "Archive inattendue."; exit 1; }
codesign --verify --deep --strict "$TMP/Frame Playlists.app"

osascript -e 'tell application "Frame Playlists" to quit' >/dev/null 2>&1 || true
rm -rf "$DEST/Frame Playlists.app"
ditto "$TMP/Frame Playlists.app" "$DEST/Frame Playlists.app"
echo "Installée : $DEST/Frame Playlists.app"
[ -n "${FRAME_PLAYLISTS_DEST:-}" ] || open "$DEST/Frame Playlists.app"
