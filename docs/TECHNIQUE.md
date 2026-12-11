# Frame Playlists : notes techniques

Tout ce qui ne sert pas à utiliser l'app : développement, publication, CLI `frame-art`,
et ce qui a été constaté sur la TV (limites réelles de l'API Art).

Testé le 2026-12-09 sur une **The Frame 50" 2025 (TQ50LS03FAUXXC)**, firmware
`p20.T-PTMFDEUC-0100-2103.1`, API Art `6.0.0.0`, depuis macOS (Wi-Fi), via
[`samsungtvws`](https://github.com/xchwarze/samsung-tv-ws-api) (`wss://TV:8002`).

Bibliothèque locale de l'app : `~/Library/Application Support/FramePlaylists/` (photos normalisées,
vignettes, `playlists.json`). Les originaux ne sont jamais touchés.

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

Le script vérifie d'abord si les données de la National Gallery of Art ont changé et, seulement dans ce cas, reconstruit et commite l'index embarqué `src/frame_art/data/nga.json` (`macos/nga_index.py`). Puis il construit l'app, signe le zip avec la clé privée Sparkle
(`~/.config/frame-art/sparkle_private_key`, hors du dépôt : sans elle, impossible de publier une
mise à jour acceptée par les apps installées), met à jour `appcast.xml`, fabrique le `.pkg`,
pousse le tag et crée la release GitHub avec le `.zip` et le `.pkg`.

## Ligne de commande

```bash
uv sync                  # Python 3.12 + samsungtvws + Pillow
uv run frame-art doctor  # diagnostic
uv run frame-art pair    # une seule fois, devant la TV : accepter « FrameArt »
```

| Commande | Rôle |
|---|---|
| `frame-art doctor` | IP, modèle, firmware, token, API Art, mode Art, nombre d'images, diaporama. Fonctionne sans appairage. |
| `frame-art pair` | Appairage : demande d'autorisation sur la TV, puis enregistrement du token. |
| `frame-art serve` | Mode serveur : voir [SERVEUR.md](SERVEUR.md). |

Option globale : `--host IP`. Hôte : `--host` > `FRAME_HOST` > dernier hôte connu > découverte SSDP puis mDNS.

Le token est stocké dans `~/.config/frame-art/token` (chmod 600, hors du dépôt), avec le
manifeste `~/.config/frame-art/manifest.json` (SHA-256 → `content_id`, dernier hôte connu).

Codes de sortie : `0` OK, `2` config, `3` TV injoignable ou en veille, `4` token absent, refusé ou corrompu,
`5` API en erreur après back-off (3 essais à 2 s puis 4 s ; 4 essais pour un upload).

L'ancien mode par périodes (`frame.toml`, `frame-art sync`, `rotate`, `list`, tâches launchd) a été retiré en
1.6.5 : les playlists et la Programmation du mode serveur le remplacent. Les images qu'il avait envoyées sur
la TV ne sont jamais retirées sans accord.

## Constats réels (The Frame 2025, API Art 6.0.0.0)

**Le diaporama de la TV tourne sur toute une catégorie**
- Le diaporama (`shuffleslideshow`, durée en minutes) tourne sur **toute** la catégorie
  (`MY-C0002` = Mes photos). Pour qu'il ne montre qu'une playlist, l'app rend « Mes photos »
  identique à la playlist : elle retire les autres photos, avec ton accord pour celles qu'elle n'a pas envoyées.
- Les **favoris** ne peuvent pas servir de playlist : `change_favorite` renvoie l'erreur `-7` sur ce modèle.
- **`select_image` coupe le diaporama**, et le réactiver ré-affiche l'image où il s'était arrêté
  (la sélection est perdue). On ne peut donc pas avoir à la fois « image choisie » et « diaporama ».
- Choix retenu : l'app ne sélectionne une image que si celle affichée n'est pas dans la playlist,
  puis relance le diaporama de la TV, qui tourne ensuite seul.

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

## Tests

```bash
uv run python -m unittest discover -s tests
```
