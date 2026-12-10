# Frame Playlists

Des **playlists de photos pour la Samsung The Frame**, depuis le Mac : une app (Dock) pour composer
ses playlists et les envoyer sur la TV, et une CLI `frame-art` pour changer d'images par périodes.
Tout passe par l'API Art locale de la TV (`wss://TV:8002`) via
[`samsungtvws`](https://github.com/xchwarze/samsung-tv-ws-api) : pas de compte, pas de cloud.

Testé le 2026-12-09 sur une **The Frame 50" 2025 (TQ50LS03FAUXXC)**, firmware
`p20.T-PTMFDEUC-0100-2103.1`, API Art `6.0.0.0`, depuis macOS (Wi-Fi).

## Installer l'app

**Le plus simple : une commande dans le Terminal.** Elle télécharge la dernière version, l'installe
dans `/Applications` et la lance, sans aucun blocage de macOS :

```bash
curl -fsSL https://raw.githubusercontent.com/Tibserre/FramePlaylists/main/install.sh | bash
```

**Ou avec l'installeur :** télécharge `FramePlaylists-x.y.z.pkg` depuis la page
[Releases](https://github.com/Tibserre/FramePlaylists/releases/latest). L'app n'est **pas notariée
par Apple** (pas de compte développeur payant), donc un double-clic est refusé la première fois :
fais **clic droit > Ouvrir** sur le `.pkg`, ou *Réglages Système > Confidentialité et sécurité >
« Ouvrir quand même »*. Une fois installée par le `.pkg`, l'app se lance normalement.

Le `.zip` de la même page sert aux mises à jour automatiques ; on peut aussi l'installer à la main
(glisser l'app dans `/Applications`, puis « Ouvrir quand même » au premier lancement).

Au premier envoi, accepte l'accès au réseau local (macOS) puis la demande d'autorisation qui
s'affiche **sur la TV**.

macOS 13 ou plus récent, Mac Apple Silicon (le build publié est arm64).

### Mises à jour

L'app embarque [Sparkle](https://sparkle-project.org) : elle vérifie le flux
[`appcast.xml`](appcast.xml) de ce dépôt une fois par jour et propose la nouvelle version, ou à la
demande avec « Rechercher une mise à jour » en bas de la barre latérale. Chaque archive est signée
(EdDSA) ; l'app refuse une mise à jour dont la signature ne correspond pas à sa clé publique.

## Utiliser l'app

Crée des playlists de photos sur le Mac (bouton « Ajouter des photos » ou glisser-déposer depuis
Photos ou le Finder), puis, une fois chez toi, **« Envoyer sur la TV »** :
- les photos manquantes sont envoyées (converties en JPEG ≤ 4K ; HEIC d'iPhone accepté) ;
- « Mes photos » est vidée de tout ce qui n'est pas dans la playlist ;
- le **diaporama de la TV** est lancé, en **aléatoire** ou **dans l'ordre**, avec un intervalle de
  3 min, 15 min, 1 h, 3 h, 12 h, 1 jour ou 1 semaine.

Chaque opération longue a son écran de progression : l'import montre chaque photo en cours de
conversion ; l'envoi détaille les étapes (connexion, lecture de la TV, envoi photo par photo avec
temps restant, retrait, diaporama). La TV accepte environ une photo toutes les 5 secondes : un
envoi interrompu reprend là où il s'est arrêté.

La TV fait ensuite tourner la playlist **seule** : le Mac n'a pas besoin de rester allumé.

Au premier envoi, l'app trouve les photos qu'elle n'a pas posées elle-même (envoyées depuis le
téléphone, par exemple). Elle **demande confirmation** en indiquant leur nombre avant de les
supprimer : la TV ne permet pas de les récupérer en pleine résolution (vignettes 384×216 seulement).

Bibliothèque locale : `~/Library/Application Support/FramePlaylists/` (photos normalisées,
vignettes, `playlists.json`). Une photo retirée de toutes les playlists est effacée de la
bibliothèque ; les originaux ne sont jamais touchés.

## Développer

```bash
uv run python -m frame_art.app          # lancer sans empaqueter (Sparkle inactif)
uv run python -m unittest discover -s tests
macos/build.sh                           # construit macos/dist/Frame Playlists.app (py2app + Sparkle, signature ad hoc)
```

Publier une version : incrémente `__version__` dans `src/frame_art/__init__.py`, commite, puis

```bash
macos/release.sh
```

Le script construit l'app, signe le zip avec la clé privée Sparkle
(`~/.config/frame-art/sparkle_private_key`, hors du dépôt : sans elle, impossible de publier une
mise à jour acceptée par les apps installées), met à jour `appcast.xml`, fabrique le `.pkg`,
pousse le tag et crée la release GitHub avec le `.zip` et le `.pkg`.

## Installation (CLI)

```bash
uv sync                          # Python 3.12 + samsungtvws + Pillow
cp frame.example.toml frame.toml # puis adapter les périodes et dossiers
uv run frame-art doctor
uv run frame-art pair            # une seule fois, devant la TV : accepter « FrameArt »
```

Le token est stocké dans `~/.config/frame-art/token` (chmod 600, hors du dépôt), avec le
manifeste `~/.config/frame-art/manifest.json` (SHA-256 → `content_id`, dernier hôte connu).

## Configuration (`frame.toml`)

```toml
# host = "192.168.1.14"   # optionnel

[default]                 # repli quand aucune période ne contient la date du jour
folder = "images/default"
mode = "fixed"            # fixed : 1re image affichée ; rotate : `frame-art rotate` fait défiler

[[period]]
name = "noel"
from = 2026-12-01         # bornes incluses
to = 2026-12-31
folder = "images/noel"    # relatif au fichier de config ; images triées par nom
mode = "rotate"
```

Formats acceptés en entrée : jpg, png, webp, heic, tiff, bmp, gif. Tout est envoyé en JPEG ;
un fichier qui n'est pas un JPEG ou qui dépasse 3840×2160 est converti et réduit avec Pillow.

## Commandes

| Commande | Rôle |
|---|---|
| `frame-art sync [--dry-run] [--prune]` | Uploade les images manquantes de la période active, puis sélectionne la première si l'image affichée n'appartient pas à la période. `--prune` supprime de la TV les images **uploadées par frame-art** hors période. Les autres photos de la TV ne sont jamais touchées. |
| `frame-art rotate` | Affiche l'image suivante de la période (cyclique). Sans effet en mode `fixed`. |
| `frame-art list` | Images de toutes les périodes : `content_id`, période (`*` = active), `▶` = affichée. |
| `frame-art doctor` | IP, modèle, firmware, token, API Art, mode Art, nombre d'images, diaporama, période active. Fonctionne sans appairage. |
| `frame-art pair` | Appairage : demande d'autorisation sur la TV, puis enregistrement du token. |

Options globales : `--host IP`, `--config chemin`, `--date AAAA-MM-JJ` (simule une date pour tester une période).

Hôte : `--host` > `FRAME_HOST` > `host` dans frame.toml > dernier hôte connu > découverte SSDP puis mDNS.

Codes de sortie : `0` OK, `2` config, `3` TV injoignable ou en veille, `4` token absent, refusé ou corrompu,
`5` API en erreur après back-off (3 essais à 2 s puis 4 s ; 4 essais pour un upload).

Idempotence : un fichier déjà uploadé (même SHA-256, `content_id` toujours présent sur la TV)
n'est pas renvoyé, et rien n'est re-sélectionné si l'image affichée appartient déjà à la période.
Une image supprimée à la main sur la TV est ré-uploadée au sync suivant.

## Constats réels (The Frame 2025, API Art 6.0.0.0)

**Hypothèse « le diaporama de Ma collection suffit » : vraie en principe, inutilisable en pratique sans supprimer de photos.**
- Le diaporama (`shuffleslideshow`, durée en minutes) tourne sur **toute** une catégorie
  (`MY-C0002` = Mes photos). Pour qu'il ne montre que la période, il faudrait retirer toutes les
  autres photos de la TV, ce que frame-art ne fait pas.
- Les **favoris** ne peuvent pas servir de playlist : `change_favorite` renvoie l'erreur `-7` sur ce modèle.
- **`select_image` coupe le diaporama**, et le réactiver ré-affiche l'image où il s'était arrêté
  (la sélection est perdue). On ne peut donc pas avoir à la fois « image choisie » et « diaporama ».
- Choix retenu : frame-art **pilote l'affichage**. `sync` sélectionne (ce qui coupe le diaporama)
  et `rotate`, lancé par launchd toutes les 6 h, fait défiler les images de la période uniquement.
  Pour revenir au diaporama de la TV : menu Art > Mes photos > Diaporama.

**Diaporama après envoi d'une playlist (app)**
- Premier envoi réel : 17 photos, « Mes photos » réduite exactement à la playlist, diaporama actif
  sans le Mac. Mais la TV a retenu « dans l'ordre » alors que l'app demandait « aléatoire »
  (réglage envoyé juste après une sélection d'image). L'app ne sélectionne plus d'image si celle
  affichée est déjà dans la playlist, relit le réglage et réessaie jusqu'à 3 fois ; elle prévient
  si la TV ne l'applique toujours pas. Le correctif n'est pas encore vérifié sur la TV.
- `MY-C0008` n'est pas une collection de photos : c'est une liste interne (l'image affichée y
  apparaît en double). Elle n'est pas touchée par l'app.

**Appairage**
- Le canal art-app (`com.samsung.art-app`) répond **sans token** : `doctor` marche avant appairage.
- Le token (8 chiffres) est délivré via le canal télécommande après acceptation sur la TV (10 s mesurées).
  La TV ferme la demande seule au bout de **30 s** (`ms.channel.timeOut`).
- Un token inconnu déclenche une **nouvelle demande d'autorisation sur la TV** à chaque connexion.
  frame-art rejette donc localement un token mal formé et n'insiste jamais sur `ms.channel.timeOut`.
  Ne pas cliquer « Refuser » : FrameArt serait bloqué
  (Paramètres > Connexion > Gestion des appareils externes pour le débloquer).
- Après acceptation, la TV réémet le **même** token pour le même nom de client.
- Le token n'est envoyé qu'à la TV appairée : son `duid` est mémorisé au premier contact (manifeste),
  un autre appareil se présentant comme une Frame est refusé (code 4).

**Limites mesurées**

| Test | Taille | Résultat |
|---|---|---|
| JPEG 4K q60 (bruit) | 3,9 Mo | OK, 5,5 s |
| JPEG 4K q85 | 6,3 Mo | OK, 5,2 s |
| JPEG 4K q100 | 16,4 Mo | OK, 7,5 s |
| JPEG 8K (7680×4320) q95 | 38,9 Mo | OK, 16,6 s |
| PNG 4K natif | 0,04 Mo | OK, 3,9 s |
| JPEG 4K courant | ~150 Ko | 3,6–4,7 s |

- Pas de limite de taille atteinte jusqu'à 39 Mo. Latence d'upload ≈ **3,7 s fixes + ~0,3 s/Mo**.
- `select_image` : ~1,4 s. Requêtes simples (`api_version`, `get_current`) : < 0,5 s.
- Stockage : `tv_flash_size: 16` (Go). Pas de quota d'upload rencontré, mais une erreur d'upload passe quand même par le back-off.
- Le firmware n'est pas exposé par l'API REST (`Unknown`) : `doctor` le lit dans le TXT AirPlay (`fv=`).

**Découverte**
- La TV ne répond pas au SSDP depuis ce Mac (aucune réponse multicast, même du routeur).
  mDNS via `dns-sd` (service `_airplay._tcp`, `manufacturer=Samsung`) fonctionne ; la TV s'annonce
  avec le nom d'hôte `localhost.local`. Comptez ~14 s pour une découverte complète ; ensuite le dernier
  hôte connu est essayé en premier (2 s). Pour un usage planifié, mieux vaut fixer `host` ou une
  réservation DHCP.
- En mode Art, la TV est « allumée » côté réseau (`PowerState: on`).
- Juste après l'extinction, l'API REST peut encore répondre avec `PowerState: standby` avant de
  se fermer : frame-art et l'app traitent ce cas comme « TV en veille ».
- **En veille** (appui long sur power) : la TV répond au ping et garde AirPlay (port 7000) ouvert,
  mais l'API (8001/8002) est fermée. frame-art sort avec le code 3 (« en veille ou éteinte ? »).
  Le Wake-on-LAN n'a pas été testé.

## Planification (sync à 8 h, rotate toutes les 6 h)

### launchd (recommandé sur macOS)

```bash
sed -e "s#__REPO__#$PWD#g" -e "s#__HOME__#$HOME#g" launchd/com.frame-art.sync.plist > ~/Library/LaunchAgents/com.frame-art.sync.plist
```

```bash
sed -e "s#__REPO__#$PWD#g" -e "s#__HOME__#$HOME#g" launchd/com.frame-art.rotate.plist > ~/Library/LaunchAgents/com.frame-art.rotate.plist
```

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.frame-art.sync.plist && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.frame-art.rotate.plist
```

Test immédiat et logs :

```bash
launchctl kickstart -p gui/$(id -u)/com.frame-art.sync && tail -f ~/Library/Logs/frame-art.log
```

Le sync tourne à 8 h 00 ; rotate à 0 h 05, 6 h 05, 12 h 05 et 18 h 05. Si le Mac dort à l'heure
prévue, launchd lance la tâche au réveil. Selon la version de macOS, le premier lancement peut
afficher une demande d'accès au « Réseau local » : l'accepter.

### cron (alternative)

```cron
0 8 * * *    cd /chemin/FramePlaylists && .venv/bin/frame-art sync   >> ~/Library/Logs/frame-art.log 2>&1
5 */6 * * *  cd /chemin/FramePlaylists && .venv/bin/frame-art rotate >> ~/Library/Logs/frame-art.log 2>&1
```

## Tests

```bash
uv run python -m unittest discover -s tests
```
