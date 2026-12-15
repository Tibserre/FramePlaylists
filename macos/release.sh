#!/bin/zsh
# Publie la version de src/frame_art/__init__.py : build, zip signé (EdDSA), appcast.xml, release GitHub.
# Prérequis : gh connecté, clé privée Sparkle dans ~/.config/frame-art/sparkle_private_key (jamais dans git).
set -euo pipefail
cd "${0:A:h}"
REPO=Tibserre/FramePlaylists
KEY=${SPARKLE_KEY:-$HOME/.config/frame-art/sparkle_private_key}
[[ -f $KEY ]] || { echo "Clé privée Sparkle absente : $KEY"; exit 1; }
[[ -z $(git status --porcelain) ]] || { echo "Dépôt non propre : commite avant de publier."; exit 1; }

# CI : on n'attend que la tâche Linux du commit publié. Les machines Mac de GitHub font parfois attendre
# plus de 15 minutes, et les mêmes tests tournent sur ce Mac juste en dessous.
SHA=$(git rev-parse HEAD)
RUN=$(gh run list --repo $REPO --commit $SHA --workflow Tests --json databaseId -q '.[0].databaseId')
[[ -n $RUN ]] || { echo "Aucune CI pour $SHA : pousse le commit avant de publier."; exit 1; }
while LINUX=$(gh run view $RUN --repo $REPO --json jobs -q '.jobs[] | select(.name | contains("ubuntu")) | .conclusion'); [[ -z $LINUX ]]; do sleep 10; done
[[ $LINUX == success ]] || { echo "CI Linux en échec ($LINUX) : rien n'est publié."; exit 1; }

(cd .. && uv run python -m unittest discover -s tests) || { echo "Tests en échec : rien n'est publié."; exit 1; }

# Index des tableaux de Washington : reconstruit et commité seulement si les données du musée ont changé.
uv run --project .. python nga_index.py
if [[ -n $(git status --porcelain ../src/frame_art/data/nga.json) ]]; then
  git add ../src/frame_art/data/nga.json
  git commit -m "Index des tableaux de la National Gallery of Art mis à jour"
fi

./build.sh
V=$(defaults read "$PWD/dist/Frame Playlists.app/Contents/Info" CFBundleShortVersionString)
gh release view "v$V" --repo $REPO >/dev/null 2>&1 && { echo "La version v$V existe déjà : incrémente __version__."; exit 1; }

# un dossier par version : generate_appcast y lit le zip et ajoute l'entrée à appcast.xml
rm -rf "releases/$V" && mkdir -p "releases/$V"
ZIP="releases/$V/FramePlaylists-$V.zip"
ditto -c -k --sequesterRsrc --keepParent "dist/Frame Playlists.app" "$ZIP"
# notes de version (macos/notes/X.Y.Z.html) : generate_appcast les met dans le flux, Sparkle les affiche
[[ -f "notes/$V.html" ]] && cp "notes/$V.html" "releases/$V/FramePlaylists-$V.html"
vendor/Sparkle/bin/generate_appcast --ed-key-file "$KEY" \
  --download-url-prefix "https://github.com/$REPO/releases/download/v$V/" \
  --link "https://github.com/$REPO" -o ../appcast.xml "releases/$V"

git add ../appcast.xml
git commit -m "Version $V"
git tag "v$V"
# Les fichiers d'abord, le flux ensuite : une app qui cherche une mise à jour ne voit jamais une version sans son zip.
PKG="$(./pkg.sh)"
git push origin "v$V"
gh release create "v$V" "$PKG" "$ZIP" --repo $REPO --title "Frame Playlists $V" --generate-notes
git push origin HEAD
echo "Publié : https://github.com/$REPO/releases/tag/v$V"
