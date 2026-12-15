"""Explorer : une base de tableaux du domaine public. Chicago et Cleveland sont interrogés en direct (API ouvertes,
sans clé) ; Washington, qui n'a pas d'API de recherche, passe par un petit index embarqué (data/nga.json).

On cherche par texte et on filtre par style, époque, sujet et musée. Dans un filtre, plusieurs choix
s'additionnent (impressionnisme OU réalisme) ; entre filtres, ils se croisent (ET des paysages).
Rien n'est embarqué dans l'app : les résultats et les aperçus viennent des musées à la demande. Pour ne pas
redemander deux fois la même chose, les réponses des musées et les vignettes sont gardées dans le dossier de
cache du système (borné, effaçable sans risque). Une image n'est téléchargée en grand qu'à l'ajout à une playlist.

Le Met n'est pas branché : son API demande une requête par tableau et bloque après une centaine d'appels.
"""
from __future__ import annotations

import base64
import hashlib
import io
import itertools
import json
import ipaddress
import os
import re
import socket
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from PIL import Image

from frame_art import cli, playlists as P

HEADERS = {"User-Agent": "FramePlaylists (https://github.com/Tibserre/FramePlaylists)",
           "AIC-User-Agent": "FramePlaylists (https://github.com/Tibserre/FramePlaylists)"}
MIN_W = 1600                     # en dessous, trop flou sur une TV 4K
MIN_RATIO, MAX_RATIO = 1.2, 2.4  # format paysage (TV 16:9), sans les rouleaux panoramiques
PAGE = 100                       # tableaux demandés à chaque musée par page, avant le tri par format

AIC, CMA, NGA, EUR = "Art Institute of Chicago", "Cleveland Museum of Art", "National Gallery of Art", "Europeana"
AIC_API = "https://api.artic.edu/api/v1/artworks/search"
AIC_IIIF = "https://www.artic.edu/iiif/2/{}/full/{},/0/default.jpg"
# Chicago n'autorise que certaines largeurs (api.artic.edu/docs) : 843 conseillée, 1686 au plus pour le domaine public.
AIC_PREVIEW_W, AIC_MAX_W = 843, 1686
CMA_API = "https://openaccess-api.clevelandart.org/api/artworks/"
NGA_IIIF = "https://api.nga.gov/iiif/{}/full/{},/0/default.jpg"
NGA_INDEX = Path(__file__).parent / "data" / "nga.json"  # construit par macos/nga_index.py
NGA_PAGE = 50
IMAGE_HOSTS = ("https://www.artic.edu/", "https://api.nga.gov/", "https://openaccess-cdn.clevelandart.org/",
               "https://api.europeana.eu/thumbnail/")
EUR_API = "https://api.europeana.eu/record/v2/search.json"
# Europeana n'a pas de champ « tableau » commun : on cherche le mot dans le type déclaré par chaque musée.
EUR_PAINTING = "proxy_dc_type:(painting OR paintings OR schilderij OR schilderijen OR peinture OR Gemälde OR maleri OR målning OR pintura OR dipinto OR maalaus)"
# Domaine public ou CC0 uniquement, grande image (4 Mpx et plus), format paysage.
EUR_FILTERS = ["TYPE:IMAGE", "IMAGE_SIZE:extra_large", "IMAGE_ASPECTRATIO:landscape",
               'RIGHTS:("http://creativecommons.org/publicdomain/mark/1.0/" OR "http://creativecommons.org/publicdomain/zero/1.0/")']
# Sujets : pas de vocabulaire commun non plus, donc le mot dans les langues des musées présents (surtout néerlandais).
EUR_SUBJECTS = {
    "Paysages": ("landscape", "landschap", "landskap", "krajina"), "Mer et bateaux": ("sea", "zee", "schepen", "ships", "zeegezicht"),
    "Rivières": ("river", "rivier"), "Montagnes": ("mountain", "berg", "bergen"), "Arbres et forêts": ("forest", "bos", "bomen", "woud"),
    "Ciels": ("clouds", "wolken", "zonsondergang"), "Fleurs": ("flowers", "bloemen"), "Natures mortes": ("stilleven", '"still life"'),
    "Animaux": ("animals", "dieren", "vee", "paarden"), "Villes et bâtiments": ("stadsgezicht", "city", "stad", "gracht"),
    "Scènes de vie": ("interieur", "genre", "boeren"), "Hiver": ("winter", "winterlandschap", "sneeuw", "ijs"),
}
MAX_DOWNLOAD = 80 * 1024 * 1024

# Filtres : nom affiché -> (valeur du champ à Chicago, paramètres de recherche à Cleveland, style à Washington).
# Cleveland n'a pas de champ « style » ni « sujet » : on y cherche le mot dans toute la notice.
STYLES = {
    "Impressionnisme": ("Impressionism", {"q": "impressionism"}, "Impressionist"),
    "Post-impressionnisme": ("Post-Impressionism", {"q": "post-impressionism"}, "Post-Impressionist"),
    "Réalisme": ("Realism", {"q": "realism"}, "Realist"),
    "Romantisme": ("romantic", {"q": "romanticism"}, "Romantic"),
    "École de Barbizon": ("Barbizon School", {"q": "barbizon"}, None),
    "Modernisme": ("Modernism", {"q": "modernism"}, None),
    "Renaissance": ("Renaissance", {"q": "renaissance"}, "Renaissance"),
    "Baroque": ("Baroque", {"q": "baroque"}, "Baroque"),
    "Rococo": ("Rococo", {"q": "rococo"}, "Rococo"),
    "Néoclassicisme": ("Neoclassicism", {"q": "neoclassical"}, "Neoclassic"),
    "Art naïf": ("Folk Art", {"q": "folk art"}, "Naive"),
    "Art japonais": ("Japanese (culture or style)", {"department": "Japanese Art"}, None),
    "Art chinois": ("Chinese (culture or style)", {"department": "Chinese Art"}, None),
}
# nom affiché -> (sujet à Chicago, mot cherché à Cleveland, mots-clés à Washington, comparés sans la casse)
SUBJECTS = {
    "Paysages": ("landscapes", "landscape", ("landscape", "riverscape")),
    "Mer et bateaux": ("boats", "sea", ("marine", "coast", "harbor", "ship", "boat", "beach")),
    "Rivières": ("river", "river", ("waterway", "river")),
    "Montagnes": ("mountains", "mountain", ("mountain",)),
    "Arbres et forêts": ("trees", "forest", ("forest", "tree", "woodland")),
    "Ciels": ("clouds", "clouds", ("sky", "cloud", "sunset", "time of day")),
    "Fleurs": ("flowers", "flowers", ("flower",)),
    "Natures mortes": ("still life", "still life", ("still life",)),
    "Animaux": ("animals", "animals", ("mammal", "horse", "bird", "animal", "dog", "cattle", "buffalo")),
    "Villes et bâtiments": ("buildings", "city", ("urban scene", "village", "topographical", "architecture", "venice", "paris")),
    "Scènes de vie": ("leisure", "genre scene", ("genre", "daily life", "amusement", "rustic")),
    "Hiver": ("snow", "winter", ("winter", "snow")),
}
PERIODS = {  # (première année, dernière année)
    "Avant 1500": (-5000, 1499),
    "XVIe siècle": (1500, 1599),
    "XVIIe siècle": (1600, 1699),
    "XVIIIe siècle": (1700, 1799),
    "XIXe siècle": (1800, 1899),
    "XXe siècle": (1900, 2100),
}
STYLE_NAMES = {v[0]: k for k, v in STYLES.items()} | {v[2]: k for k, v in STYLES.items() if v[2]}
# Image de couverture de chaque catégorie (identifiant de tableau), choisie une fois pour toutes :
# la page d'accueil d'Explorer s'affiche sans lancer une recherche par carte.
COVERS = {
    "Romantisme": "nga-c49fa4a0-1e3a-4038-b7dd-ad9036146e73",
    "Rococo": "nga-fc864ff2-edf7-44cd-bd9e-0fa0d167d816",
    "Art naïf": "nga-89c7ca73-4ed4-4060-a980-091e73f67cd7",
    "Impressionnisme": "aic-6644829f-f292-c5c4-a73c-0356a6fdbf0d",
    "Post-impressionnisme": "aic-2d484387-2509-5e8e-2c43-22f9981972eb",
    "Réalisme": "aic-5dca7347-c6dc-24dd-d073-d705b9cdc575",
    "École de Barbizon": "aic-ad3280c6-611a-c136-29b8-8f303a02f416",
    "Modernisme": "aic-50034c7f-ce51-00f1-430e-a6f7efc233fc",
    "Renaissance": "aic-aa870b0d-5a1b-660a-6dc6-56c12109cf6e",
    "Baroque": "aic-d9bde524-38b2-4262-3338-e4d06a50746d",
    "Néoclassicisme": "aic-2cdaa4b6-c9d0-7230-952b-690b8e1cf4df",
    "Art japonais": "aic-86e919b9-d366-b3ca-d26f-4c16880474a3",
    "Art chinois": "aic-48450f9e-295e-604b-851e-ad66a30712a5",
    "Paysages": "aic-a38e2828-ec6f-ece1-a30f-70243449197b",
    "Mer et bateaux": "aic-95be2572-b53d-8e7b-abc9-10eb48d4fa5d",
    "Rivières": "aic-237c25a2-6051-a8e7-1610-a01938d4deab",
    "Montagnes": "aic-d4ca6321-8656-3d3f-a362-2ee297b2b813",
    "Arbres et forêts": "aic-18dd28cc-ae57-b852-cbc4-d184c6f0555d",
    "Ciels": "aic-8641479e-c93e-f1a8-9925-19be061706da",
    "Fleurs": "aic-0729fbba-51e3-a2d7-6d4d-61c2be62af3f",
    "Natures mortes": "aic-52ac8996-3460-cf71-cb42-5c4d0aa29b74",
    "Animaux": "aic-65db9e21-83c3-1cc6-7240-1e1996d87f52",
    "Villes et bâtiments": "aic-f8fd76e9-c396-5678-36ed-6a348c904d27",
    "Scènes de vie": "aic-78c80988-6524-cec7-c661-a4c0a706d06f",
    "Hiver": "aic-fa96ef54-c3b1-8f4d-390a-219f7bc64c4a",
    "Avant 1500": "aic-97908967-4d35-cde9-6d90-7e90d3fa1dd6",
    "XVIe siècle": "aic-5f5b4009-7e1c-2e07-8b3e-ae59a3cf9c4c",
    "XVIIe siècle": "aic-f2021182-1302-f76f-97f1-4e7850030e3b",
    "XVIIIe siècle": "aic-4c44ca9b-ed2f-154a-2d2e-c3f25ff9e7a2",
    "XIXe siècle": "aic-0f1cc0e0-e42e-be16-3f71-2022da38cb93",
    "XXe siècle": "aic-18ab0c35-e35c-0216-9afd-f93357920db1",
}

CACHE = Path(os.environ["FRAME_PLAYLISTS_CACHE"]).expanduser() if os.environ.get("FRAME_PLAYLISTS_CACHE") \
    else P.user_dir("~/Library/Caches", "XDG_CACHE_HOME", "~/.cache")
API_TTL = 7 * 86400     # une réponse de musée sert une semaine
MAX_THUMBS = 3000       # vignettes gardées sur disque (environ 100 Mo au plus)
MAX_CMA_REQUESTS = 6    # Cleveland n'a pas de « OU » : une requête par combinaison style × sujet

_found: dict[tuple, dict] = {}  # recherche -> résultat
_api: dict[str, dict] = {}      # requête -> réponse du musée (copie mémoire du cache disque)
_nga: list | None = None        # index de Washington, chargé à la première recherche
_images: dict[str, dict] = {}   # tableau -> adresses de ses images (jamais fournies par l'interface)
MAX_MEMO, MAX_IMAGES = 200, 20000  # un serveur tourne des mois : ces mémoires ne grossissent pas sans fin


def remember(memo: dict, key, value):
    """Mémoire bornée : pleine, elle repart de zéro (le cache disque répond à sa place)."""
    if len(memo) >= MAX_MEMO:
        memo.clear()
    memo[key] = value
    return value


def fits(width, height) -> bool:
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return False
    return w >= MIN_W and h > 0 and MIN_RATIO <= w / h <= MAX_RATIO


def caption(title, artist, date, source) -> str:
    who = ", ".join(x for x in (artist, date) if x)
    return " · ".join(x for x in (title, who, source) if x)


def aic_images(image_id: str, width: int = AIC_MAX_W) -> dict:
    return {"small": AIC_IIIF.format(image_id, 400), "big": AIC_IIIF.format(image_id, AIC_PREVIEW_W),
            "full": AIC_IIIF.format(image_id, AIC_MAX_W if width >= AIC_MAX_W else 1200)}


def work(wid, title, artist, date, source, tags, images, credit=None) -> dict:
    _images.pop(wid, None)  # remis en fin de file : un tableau encore affiché n'est pas le premier oublié
    _images[wid] = images
    if len(_images) > MAX_IMAGES:
        for old in list(_images)[:MAX_IMAGES // 2]:
            del _images[old]
    return {"id": wid, "title": title or "Sans titre", "artist": artist or "", "date": date or "", "source": source,
            "tags": [t for t in tags if t], "caption": caption(title, artist, date, credit or source)}


def sources() -> list[str]:
    """Les musées interrogés ; Europeana seulement si l'utilisateur a enregistré sa clé."""
    return [AIC, NGA, CMA] + ([EUR] if api_key("europeana") else [])


def facets() -> dict:
    """Catégories proposées sur l'accueil d'Explorer, avec leur image de couverture."""
    def cards(names):
        out = []
        for name in names:
            cover = COVERS.get(name, "")
            if cover:
                _images.setdefault(cover, (aic_images if cover.startswith("aic-") else nga_images)(cover[4:]))
            out.append({"name": name, "cover": cover})
        return out
    return {"styles": cards(STYLES), "periods": cards(PERIODS), "subjects": cards(SUBJECTS), "sources": sources()}


def cached_json(method: str, url: str, payload: dict, headers: dict | None = None) -> dict:
    """Réponse JSON d'un musée, redemandée seulement si elle n'est ni en mémoire ni récente sur le disque."""
    key = hashlib.sha256(json.dumps([method, url, payload], sort_keys=True).encode()).hexdigest()[:32]
    if key in _api:
        return _api[key]
    f = CACHE / "api" / f"{key}.json"
    try:
        if time.time() - f.stat().st_mtime < API_TTL:
            return remember(_api, key, json.loads(f.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    # `headers` porte une clé d'API éventuelle : elle n'entre ni dans le nom du fichier de cache ni dans son contenu
    r = (requests.post(url, json=payload, headers=HEADERS, timeout=30) if method == "POST"
         else requests.get(url, params=payload, headers={**HEADERS, **(headers or {})}, timeout=30,
                           allow_redirects=not headers))  # avec une clé : pas de redirection, elle ne part que chez le service
    r.raise_for_status()
    remember(_api, key, r.json())
    try:  # le cache est un confort : une erreur d'écriture ne doit pas faire échouer la recherche
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(_api[key]), encoding="utf-8")
        tmp.replace(f)
    except OSError:
        pass
    return _api[key]


def any_of(clauses: list[dict]) -> dict:
    return clauses[0] if len(clauses) == 1 else {"bool": {"should": clauses, "minimum_should_match": 1}}


def aic_search(q, styles, periods, subjects, page) -> tuple[list[dict], bool]:
    """Chicago sait faire le « OU » : une seule requête, quel que soit le nombre de choix."""
    must = [{"term": {"is_public_domain": True}}, {"term": {"artwork_type_title.keyword": "Painting"}}]
    if q:
        must.append({"multi_match": {"query": q, "operator": "and", "fields":
                                     ["title^2", "artist_title^2", "subject_titles", "style_titles", "classification_titles"]}})
    if styles:
        must.append(any_of([{"match_phrase": {"style_titles": STYLES[s][0]}} for s in styles]))
    if subjects:
        must.append(any_of([{"match_phrase": {"subject_titles": SUBJECTS[s][0]}} for s in subjects]))
    if periods:
        must.append(any_of([{"range": {"date_start": {"gte": PERIODS[p][0], "lte": PERIODS[p][1]}}} for p in periods]))
    body = {"query": {"bool": {"must": must}}, "limit": PAGE, "page": page,
            "fields": ["id", "title", "image_id", "artist_title", "date_display", "style_title", "thumbnail"]}
    data = cached_json("POST", AIC_API, body)
    out = []
    for w in data["data"]:
        t, i = w.get("thumbnail") or {}, w.get("image_id")
        if i and fits(t.get("width"), t.get("height")):
            out.append(work(f"aic-{i}", w.get("title"), w.get("artist_title"), w.get("date_display"), AIC,
                            [STYLE_NAMES.get(w.get("style_title"))], aic_images(i, t["width"])))
    return out, page < data["pagination"]["total_pages"]


def cma_search(q, styles, periods, subjects, page) -> tuple[list[dict], bool]:
    """Cleveland cherche des mots dans la notice, sans « OU » : une requête par combinaison style × sujet,
    chacune gardée en cache (ajouter un choix ne redemande que la nouvelle combinaison). Les époques
    passent par une seule plage de dates, affinée ici."""
    combos = list(itertools.product(styles or [""], subjects or [""]))
    # Trop de combinaisons pour une page : elles passent par paquets de MAX_CMA_REQUESTS, un paquet par page,
    # puis on recommence un cran plus loin dans les résultats. Aucune n'est laissée de côté.
    packs = -(-len(combos) // MAX_CMA_REQUESTS)
    pack, inner = (page - 1) % packs, (page - 1) // packs + 1
    lists, more = [], pack < packs - 1
    for n, (style, subject) in enumerate(combos):
        mine = n // MAX_CMA_REQUESTS == pack
        if not mine and pack < packs - 1:
            continue
        params = {"cc0": 1, "has_image": 1, "type": "Painting", "limit": PAGE, "skip": (inner - 1) * PAGE,
                  "fields": "id,title,creators,creation_date,creation_date_earliest,images"}
        words = [q] if q else []
        if style:
            extra = dict(STYLES[style][1])
            words += [extra.pop("q")] if "q" in extra else []
            params.update(extra)
        if subject:
            words.append(SUBJECTS[subject][1])
        if words:
            params["q"] = " ".join(words)
        if periods:
            params["created_after"] = min(PERIODS[p][0] for p in periods)
            params["created_before"] = max(PERIODS[p][1] for p in periods)
        data = cached_json("GET", CMA_API, params)
        more = more or params["skip"] + PAGE < data["info"]["total"]
        if not mine:  # dernier paquet : les précédents (déjà en cache) disent seulement s'il reste un tour à faire
            continue
        out = []
        for w in data["data"]:
            im, year = w.get("images") or {}, w.get("creation_date_earliest")
            web, full = im.get("web") or {}, im.get("print") or {}
            if periods and not any(PERIODS[p][0] <= (year if year is not None else 99999) <= PERIODS[p][1] for p in periods):
                continue
            if web.get("url") and full.get("url") and fits(full.get("width"), full.get("height")):
                artist = ((w.get("creators") or [{}])[0].get("description") or "").split(" (")[0]
                out.append(work(f"cma-{w['id']}", w.get("title"), artist, w.get("creation_date"), CMA, [],
                                {"small": web["url"], "big": web["url"], "full": full["url"]}))
        lists.append(out)
    return interleave(lists), more


# ---------------------------------------------------------------- clés d'API de l'utilisateur

KEYS = cli.STATE_DIR / "api_keys.json"  # à côté du jeton de la TV, lisible par l'utilisateur seul
# Services qui demandent une clé personnelle : identifiant -> {"name", "url" (où obtenir la clé), "note"}.
SERVICES: dict[str, dict] = {
    "europeana": {"name": "Europeana", "url": "https://www.europeana.eu/account/api-keys",
                  "note": "Collections de musées européens. Clé personnelle gratuite, réservée à ton usage : ne la partage pas.",
                  "how": "Connecte-toi ou crée un compte gratuit sur le site : ta clé personnelle s'affiche sur la page des clés d'API. Copie-la."},
}


def eur_check(key: str) -> None:
    """Une recherche vide, hors cache : dit tout de suite si Europeana accepte la clé."""
    try:
        r = requests.get(EUR_API, params={"query": EUR_PAINTING, "rows": 0}, headers={**HEADERS, "X-Api-Key": key},
                         timeout=30, allow_redirects=False)  # pas de redirection : la clé ne part que chez Europeana
    except requests.RequestException:
        raise cli.Fail(cli.EXIT_API, "Impossible de vérifier la clé pour l'instant (réseau ou service indisponible). Réessaie.") from None
    if r.status_code in (401, 403):
        raise cli.Fail(cli.EXIT_CONFIG, "Cette clé est refusée. Vérifie que tu l'as copiée en entier.")
    if r.status_code != 200:
        raise cli.Fail(cli.EXIT_API, "Impossible de vérifier la clé pour l'instant (réseau ou service indisponible). Réessaie.")


CHECKS = {"europeana": eur_check}  # service -> essai réel de la clé avant de l'enregistrer


def load_keys() -> dict:
    try:
        return json.loads(KEYS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def api_key(service: str) -> str:
    return load_keys().get(service, "")


SOON = ("The Metropolitan Museum of Art", "Smithsonian", "Harvard Art Museums")  # annoncés dans l'app, pas encore branchés

PHOTO_DIR = Path(__file__).parent / "ui" / "museums"
C = "https://commons.wikimedia.org/wiki/File:"
# Photo de chaque carte : musée -> (fichier, lieu montré, auteur, licence, page d'origine). Licences à crédit obligatoire : page Crédits de l'app.
PHOTOS: dict[str, tuple[str, str, str, str, str]] = {
    AIC: ("aic", "Art Institute of Chicago", "Gorup de Besanez", "CC BY-SA 4.0", C + "Ame05068_01.jpg"),
    CMA: ("cma", "Cleveland Museum of Art", "Erik Drost", "CC BY 2.0", C + "Cleveland_Museum_of_Art_(51239916541).jpg"),
    NGA: ("nga", "National Gallery of Art, Washington", "APK", "CC BY 4.0", C + "Gallery_28,_National_Gallery_of_Art.jpg"),
    EUR: ("europeana", "Rijksmuseum, Amsterdam", "Gerd Eichmann", "CC BY-SA 4.0", C + "Amsterdam-762-Rijksmuseum-2015-gje.jpg"),
    SOON[0]: ("met", "The Metropolitan Museum of Art, New York", "Epicgenius", "CC BY-SA 4.0", C + "5_Av_Apr_2023_28.jpg"),
    SOON[1]: ("smithsonian", "Smithsonian Institution Building, Washington", "Geiserich77", "CC BY-SA 3.0", C + "12072012_Smithsonian_Building_03.jpg"),
    SOON[2]: ("harvard", "Harvard Art Museums, Cambridge", "ajay_suresh", "CC BY 4.0", C + "Harvard_Art_Museums_(54941166385).jpg"),
}


def photos() -> list[dict]:
    """Les photos des cartes, prêtes à afficher, avec de quoi créditer leur auteur."""
    out = []
    for name, (file, place, author, licence, url) in PHOTOS.items():
        data = base64.b64encode((PHOTO_DIR / f"{file}.jpg").read_bytes()).decode()
        out.append({"name": name, "place": place, "author": author, "licence": licence, "url": url, "src": "data:image/jpeg;base64," + data})
    return out


def services() -> list[dict]:
    """Tous les musées pour la page Paramètres : inclus, à clé (sans jamais renvoyer la clé à l'interface), à venir."""
    keys = load_keys()
    return ([{"id": "", "name": n, "state": "included"} for n in (AIC, CMA, NGA)]
            + [{"id": i, **s, "set": bool(keys.get(i)), "state": "set" if keys.get(i) else "add"} for i, s in SERVICES.items()]
            + [{"id": "", "name": n, "state": "soon"} for n in SOON])


def set_key(service: str, value: str) -> None:
    """Enregistre la clé d'un service ; une valeur vide la supprime."""
    if service not in SERVICES:
        raise cli.Fail(cli.EXIT_CONFIG, "Service inconnu.")
    value = str(value or "").strip()
    if value and not re.fullmatch(r"[\x21-\x7e]{8,200}", value):
        raise cli.Fail(cli.EXIT_CONFIG, "Cette clé n'a pas la forme attendue (8 à 200 caractères, sans espace).")
    if value and service in CHECKS:
        CHECKS[service](value)
    keys = load_keys()
    keys.pop(service, None)
    if value:
        keys[service] = value
    cli.save_private_json(KEYS, keys)
    _found.clear()  # les recherches mémorisées ne tenaient pas compte de cette source


def nga_images(uuid: str, width: int = 3840) -> dict:
    return {"small": NGA_IIIF.format(uuid, 400), "big": NGA_IIIF.format(uuid, 1200), "full": NGA_IIIF.format(uuid, min(3840, width))}


def nga_works() -> list[dict]:
    """L'index embarqué, lu une fois. Absent ou illisible : Washington ne propose simplement rien."""
    global _nga
    if _nga is None:
        try:
            data = json.loads(NGA_INDEX.read_text(encoding="utf-8"))
            _nga = [dict(zip(data["fields"], w)) for w in data["works"]]
        except (OSError, ValueError, KeyError):
            _nga = []
        for w in _nga:
            w["text"] = " ".join([w["title"], w["artist"], w["style"], *w["terms"]]).lower()
            w["keys"] = " | ".join(w["terms"]).lower()
    return _nga


def nga_search(q, styles, periods, subjects, page) -> tuple[list[dict], bool]:
    """Washington : aucun appel réseau, tout se filtre dans l'index."""
    wanted = {STYLES[s][2] for s in styles}
    found = [w for w in nga_works()
             if all(word in w["text"] for word in q.split())
             and (not styles or w["style"] in wanted)
             and (not subjects or any(k in w["keys"] for s in subjects for k in SUBJECTS[s][2]))
             and (not periods or any(PERIODS[p][0] <= (w["year"] if w["year"] is not None else 99999) <= PERIODS[p][1] for p in periods))]
    part = found[(page - 1) * NGA_PAGE:page * NGA_PAGE]
    return [work(f"nga-{w['uuid']}", w["title"], w["artist"], w["date"], NGA, [STYLE_NAMES.get(w["style"])],
                 nga_images(w["uuid"], w["width"])) for w in part], page * NGA_PAGE < len(found)


def first_text(aware: dict | None, plain: list | None = None) -> str:
    """Europeana donne les textes par langue : le français, sinon l'anglais, sinon ce qu'il y a. Les URI sont ignorées."""
    aware = aware or {}
    values = [v for lang in ("fr", "en", "def", *aware) for v in aware.get(lang, [])] + list(plain or [])
    return next((" ".join(v.split()) for v in values if isinstance(v, str) and v.strip() and not v.startswith("http")), "")


def eur_search(q, styles, periods, subjects, page) -> tuple[list[dict], bool]:
    """Europeana (avec la clé de l'utilisateur) : surtout Rijksmuseum, Mauritshuis, Galerie nationale slovaque.
    Pas de champ « style » : dès qu'un style est choisi, Europeana ne propose rien plutôt que du hors-sujet."""
    key = api_key("europeana")
    if not key or styles:
        return [], False
    query = [EUR_PAINTING] + [f'"{w}"' for w in re.findall(r"[\w'-]+", q)]
    if subjects:
        query.append("(" + " OR ".join(term for s in subjects for term in EUR_SUBJECTS[s]) + ")")
    qf = list(EUR_FILTERS)
    if periods:
        qf.append("YEAR:(" + " OR ".join(f"[{max(PERIODS[p][0], 0)} TO {PERIODS[p][1]}]" for p in periods) + ")")
    data = cached_json("GET", EUR_API, {"query": " AND ".join(query), "qf": qf, "media": "true", "thumbnail": "true", "profile": "rich",
                                       "rows": PAGE, "start": (page - 1) * PAGE + 1}, {"X-Api-Key": key})
    if not data.get("success"):
        raise ValueError(data.get("error") or "réponse Europeana invalide")
    out = []
    for it in data.get("items", []):
        full, thumb = (it.get("edmIsShownBy") or [""])[0], (it.get("edmPreview") or [""])[0]
        if not full.startswith("https://") or not thumb.startswith(IMAGE_HOSTS):
            continue
        museum_name = (it.get("dataProvider") or [""])[0]
        artist = first_text(it.get("dcCreatorLangAware")) or first_text({"def": [a.get("def", "") for a in it.get("edmAgentLabel") or []]})
        out.append(work(f"eur-{it['id']}", first_text(it.get("dcTitleLangAware"), it.get("title")), artist, (it.get("year") or [""])[0], EUR,
                        [museum_name], {"small": thumb + "&size=w400", "big": full, "full": full},
                        credit=f"{museum_name} (via Europeana)" if museum_name else EUR))
    seen = (page - 1) * PAGE + len(data.get("items", []))
    return out, seen < min(data.get("totalResults", 0), 1000)  # Europeana ne pagine que les 1000 premiers résultats


def interleave(lists: list[list[dict]]) -> list[dict]:
    """Un tableau de chaque liste à tour de rôle, sans doublon."""
    seen, out = set(), []
    for row in itertools.zip_longest(*lists):
        for w in row:
            if w and w["id"] not in seen:
                seen.add(w["id"])
                out.append(w)
    return out


def chosen(values, allowed) -> list[str]:
    values = [values] if isinstance(values, str) else list(values or [])
    return [v for v in allowed if v in values]  # ordre stable : la même sélection donne la même clé de cache


def search(q="", style=(), period=(), subject=(), source=(), page=1) -> dict:
    """Peintures du domaine public, en paysage et assez grandes, des musées branchés. Les résultats des
    musées sont entrelacés. Un musée en panne n'empêche pas l'autre de répondre."""
    q, page = " ".join(str(q or "").split())[:80].lower(), max(1, int(page))
    styles, periods, subjects = chosen(style, STYLES), chosen(period, PERIODS), chosen(subject, SUBJECTS)
    sources_ = chosen(source, sources()) or sources()
    key = (q, *map(tuple, (styles, periods, subjects, sources_)), page)
    if key in _found:
        return _found[key]
    engines = [e for name, e in ((AIC, aic_search), (NGA, nga_search), (CMA, cma_search), (EUR, eur_search)) if name in sources_]

    def run(engine):
        try:
            return engine(q, styles, periods, subjects, page)
        except (requests.RequestException, ValueError, KeyError) as e:
            return e
    with ThreadPoolExecutor(len(engines)) as pool:
        results = list(pool.map(run, engines))
    good = [r for r in results if not isinstance(r, Exception)]
    bad = [r for r in results if isinstance(r, Exception)]
    if bad and not any(r[0] for r in good):  # rien à montrer et au moins un musée en panne : on le dit
        raise cli.Fail(cli.EXIT_UNREACHABLE, f"Les musées ne répondent pas ({type(bad[0]).__name__}). "
                                             "Vérifie ta connexion internet et réessaie.")
    result = {"works": interleave([r[0] for r in good]), "more": any(r[1] for r in good)}
    if len(good) == len(results):  # une réponse partielle n'est pas mémorisée : on réessaiera le musée en panne
        remember(_found, key, result)
    return result


def public_host(url: str) -> bool:
    """Vrai si l'adresse est en https et que son nom ne désigne aucune machine privée ou locale."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def fetch_public(url: str) -> bytes:
    """Image hébergée par un musée partenaire d'Europeana, donc sur un hôte qu'on ne connaît pas d'avance.
    Garde-fous : https seulement, jamais vers une adresse privée (y compris après redirection, suivie à la main,
    trois au plus), et taille bornée.
    Le nom est résolu ici puis de nouveau par requests : un DNS malveillant pourrait répondre une adresse privée la
    seconde fois. Ce qui le neutralise : la connexion est en https avec vérification du certificat, et une machine du
    réseau privé n'a pas le certificat du nom demandé ; la poignée de main échoue avant qu'aucune requête ne parte.
    shortcut: l'adresse réellement jointe n'est pas revérifiée (urllib3 ne l'expose pas simplement) ; à faire si un
    jour une source autorise le http ou désactive la vérification des certificats."""
    for _ in range(4):
        if not public_host(url):
            raise cli.Fail(cli.EXIT_CONFIG, "Adresse d'image refusée.")
        with requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=90, allow_redirects=False, stream=True) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                url = urllib.parse.urljoin(url, r.headers["Location"])
                continue
            r.raise_for_status()
            data = r.raw.read(MAX_DOWNLOAD + 1, decode_content=True)
            if r.status_code != 200 or len(data) > MAX_DOWNLOAD:
                raise cli.Fail(cli.EXIT_UNREACHABLE, "Le musée n'a pas renvoyé une image utilisable.")
            return data
    raise cli.Fail(cli.EXIT_UNREACHABLE, "Trop de redirections.")


def fetch(wid: str, size: str) -> bytes:
    if wid not in _images:
        raise cli.Fail(cli.EXIT_CONFIG, "Tableau inconnu.")
    url = _images[wid][size]
    if wid.startswith("eur-") and size != "small":
        return fetch_public(url)
    # Les musées fournissent l'adresse de leurs images dans leur réponse : on ne télécharge que chez eux, sans redirection.
    if not url.startswith(IMAGE_HOSTS):
        raise cli.Fail(cli.EXIT_CONFIG, "Adresse d'image inattendue.")
    r = requests.get(url, headers=HEADERS, timeout=90, allow_redirects=False)
    r.raise_for_status()
    if r.status_code != 200:
        raise cli.Fail(cli.EXIT_UNREACHABLE, "Le musée n'a pas renvoyé l'image.")
    return r.content


def preview(wid: str, big: bool = False) -> str:
    """Aperçu d'un tableau. Il passe par Python parce que Chicago refuse les requêtes d'images sans l'en-tête
    AIC-User-Agent. Les vignettes (30 Ko environ) sont gardées dans le cache ; la grande image ne l'est pas."""
    if big:
        data = fetch(wid, "big")
        if wid.startswith("eur-"):  # pas de taille intermédiaire chez Europeana : on réduit l'original pour l'aperçu
            with Image.open(io.BytesIO(data)) as im:
                im = im.convert("RGB")
                im.thumbnail((1600, 1600))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=85)
                data = buf.getvalue()
        return "data:image/jpeg;base64," + base64.b64encode(data).decode()
    if wid not in _images:
        raise cli.Fail(cli.EXIT_CONFIG, "Tableau inconnu.")
    f = CACHE / "thumbs" / f"{hashlib.sha256(wid.encode()).hexdigest()[:32]}.jpg"
    try:
        data = f.read_bytes()
    except OSError:
        with Image.open(io.BytesIO(fetch(wid, "small"))) as im:  # Cleveland ne sert pas plus petit que 900 px
            im = im.convert("RGB")
            im.thumbnail((480, 480))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=80)
            data = buf.getvalue()
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(f".{os.getpid()}.{time.monotonic_ns()}.tmp")
            tmp.write_bytes(data)
            tmp.replace(f)
        except OSError:
            pass
    return "data:image/jpeg;base64," + base64.b64encode(data).decode()


def trim_cache() -> None:
    """Borne le cache : réponses trop vieilles supprimées, et pas plus de MAX_THUMBS vignettes (les plus anciennes partent)."""
    try:
        for f in (CACHE / "api").glob("*.json"):
            if time.time() - f.stat().st_mtime > API_TTL:
                f.unlink()
        thumbs = sorted((CACHE / "thumbs").glob("*.jpg"), key=lambda f: f.stat().st_mtime)
        for f in thumbs[:max(0, len(thumbs) - MAX_THUMBS)]:
            f.unlink()
    except OSError:
        pass


def import_work(wid: str, text: str) -> str:
    """Télécharge un tableau en grand et l'ajoute à la bibliothèque comme une photo. Renvoie son SHA."""
    data = fetch(wid, "full")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "tableau.jpg"
        tmp.write_bytes(data)
        sha = P.import_photo(str(tmp))
    P.set_caption(sha, str(text)[:300])
    return sha
