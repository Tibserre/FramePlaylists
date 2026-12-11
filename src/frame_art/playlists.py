"""Playlists : bibliothèque locale de photos + envoi d'une playlist complète sur la TV.

La TV fait ensuite tourner la playlist seule (diaporama natif sur « Mes photos »), Mac éteint.
"""
from __future__ import annotations

import base64
import fcntl
import hashlib
import io
import ipaddress
import json
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from pillow_heif import register_heif_opener

from frame_art import cli

register_heif_opener()  # photos iPhone (.heic)

def user_dir(mac: str, xdg: str, fallback: str) -> Path:
    """Dossier de l'app selon le système : ~/Library/… sur Mac, la convention XDG ailleurs (Linux, Raspberry Pi)."""
    if sys.platform == "darwin":
        return Path(mac).expanduser() / "FramePlaylists"
    return Path(os.environ.get(xdg) or fallback).expanduser() / "FramePlaylists"


LIB = Path(os.environ["FRAME_PLAYLISTS_HOME"]).expanduser() if os.environ.get("FRAME_PLAYLISTS_HOME") \
    else user_dir("~/Library/Application Support", "XDG_DATA_HOME", "~/.local/share")
PHOTOS, THUMBS, DB = LIB / "photos", LIB / "thumbs", LIB / "playlists.json"
# valeurs proposées par le menu Diaporama de la TV (minutes)
INTERVALS = [3, 15, 60, 180, 720, 1440, 10080]


_LOCK = threading.RLock()  # l'UI appelle en parallèle : les écritures de playlists.json passent une par une
_held = 0


def locked(fn):
    """Lire, modifier, écrire : un seul à la fois, dans ce programme (_LOCK) et entre programmes (verrou de
    fichier) : l'app et le serveur lancés sur la même machine partagent la bibliothèque."""
    def wrapper(*a, **kw):
        global _held
        with _LOCK:
            if _held:  # appel imbriqué : le verrou de fichier est déjà pris, le reprendre bloquerait
                return fn(*a, **kw)
            LIB.mkdir(parents=True, exist_ok=True)
            with open(LIB / "lock", "w") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                _held = 1
                try:
                    return fn(*a, **kw)
                finally:
                    _held = 0
    wrapper.__name__ = fn.__name__
    return wrapper


SHA = re.compile(r"^[0-9a-f]{64}$")


def check_sha(sha: str) -> str:
    """Les identifiants de photo arrivent du JS : jamais utilisés comme chemin sans validation."""
    if not isinstance(sha, str) or not SHA.match(sha):
        raise ValueError(f"identifiant de photo invalide : {sha!r}")
    return sha


def load() -> dict:
    try:
        return json.loads(DB.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"playlists": [], "active": None, "pushed_at": None}
    except ValueError:
        # surtout pas « aucune playlist » : l'écriture suivante viderait la bibliothèque et le nettoyage ses photos
        raise cli.Fail(cli.EXIT_CONFIG, f"Le fichier des playlists est illisible : {DB}. Rien n'a été modifié ; "
                       "répare-le ou remets une sauvegarde.")


def save(db: dict) -> None:
    LIB.mkdir(parents=True, exist_ok=True)
    tmp = DB.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(db, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(DB)


def get(db: dict, pid: str) -> dict:
    for p in db["playlists"]:
        if p["id"] == pid:
            return p
    raise KeyError(pid)


@locked
def create(name: str) -> dict:
    db = load()
    p = {"id": uuid.uuid4().hex[:8], "name": name.strip() or "Sans titre", "photos": [], "shuffle": True, "interval": 60}
    db["playlists"].append(p)
    save(db)
    return p


@locked
def update(pid: str, **fields) -> dict:
    db = load()
    p = get(db, pid)
    if "photos" in fields:
        photos = [check_sha(x) for x in fields["photos"]]
        if not all((PHOTOS / f"{x}.jpg").exists() for x in photos):
            raise ValueError("photo absente de la bibliothèque")
        p["photos"] = photos
    if "name" in fields:
        p["name"] = str(fields["name"]).strip()[:80] or "Sans titre"
    if "shuffle" in fields:
        p["shuffle"] = bool(fields["shuffle"])
    if "interval" in fields:
        p["interval"] = int(fields["interval"])
    if p["interval"] not in INTERVALS:
        raise ValueError(f"intervalle non supporté : {p['interval']}")
    save(db)
    return p


@locked
def delete(pid: str) -> None:
    db = load()
    db["playlists"] = [p for p in db["playlists"] if p["id"] != pid]
    if db.get("active") == pid:
        db["active"] = None
    save(db)
    gc(db)


def import_photo(path: str) -> str:
    """Normalise en JPEG ≤ 4K (ce qui sera envoyé), stocke par SHA-256 : doublons fusionnés."""
    data = cli.to_jpeg(Path(path))
    sha = hashlib.sha256(data).hexdigest()
    PHOTOS.mkdir(parents=True, exist_ok=True)
    THUMBS.mkdir(parents=True, exist_ok=True)
    if not (THUMBS / f"{sha}.jpg").exists():
        tag = threading.get_ident()
        (PHOTOS / f"{sha}.{tag}.tmp").write_bytes(data)
        (PHOTOS / f"{sha}.{tag}.tmp").replace(PHOTOS / f"{sha}.jpg")
        with Image.open(io.BytesIO(data)) as im:
            im.thumbnail((480, 480))
            im.save(THUMBS / f"{sha}.{tag}.tmp", "JPEG", quality=80)
        (THUMBS / f"{sha}.{tag}.tmp").replace(THUMBS / f"{sha}.jpg")  # vignette en dernier = photo complète
    return sha


def import_error(name: str, e: Exception) -> str:
    return f"{name} : {'format non reconnu' if 'cannot identify' in str(e) else e}"


def add_photos(pid: str, paths: list[str]) -> tuple[dict, list[str]]:
    errors, shas = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:  # conversions en parallèle, ordre conservé
        for p, fut in [(p, pool.submit(import_photo, p)) for p in paths]:
            try:
                shas.append(fut.result())
            except Exception as e:  # fichier illisible : on continue avec les autres
                errors.append(import_error(Path(p).name, e))
    return append_photos(pid, shas), errors


@locked
def append_photos(pid: str, shas: list[str]) -> dict:
    shas = [check_sha(x) for x in shas]
    if not all((THUMBS / f"{x}.jpg").exists() for x in shas):
        raise ValueError("photo absente de la bibliothèque")
    db = load()
    pl = get(db, pid)
    for s in shas:
        if s not in pl["photos"]:
            pl["photos"].append(s)
    save(db)
    return pl


@locked
def remove_photo(pid: str, sha: str) -> dict:
    check_sha(sha)
    db = load()
    pl = get(db, pid)
    pl["photos"] = [s for s in pl["photos"] if s != sha]
    save(db)
    gc(db)
    return pl


@locked
def set_caption(sha: str, text: str) -> None:
    """Légende d'un tableau importé d'un musée (titre, artiste, source).
    shortcut: les légendes des photos supprimées restent dans le fichier, à purger dans gc si ça grossit."""
    db = load()
    db.setdefault("captions", {})[check_sha(sha)] = text
    save(db)


def gc(db: dict) -> None:
    """Supprime de la bibliothèque les photos qui ne sont plus dans aucune playlist."""
    used = {s for p in db["playlists"] for s in p["photos"]}
    for d in (PHOTOS, THUMBS):
        if d.is_dir():
            for f in d.glob("*.jpg"):
                # < 10 min : import en cours, pas encore rattaché à une playlist
                if f.stem not in used and time.time() - f.stat().st_mtime > 600:
                    f.unlink()


def thumb(sha: str) -> str:
    check_sha(sha)
    return "data:image/jpeg;base64," + base64.b64encode((THUMBS / f"{sha}.jpg").read_bytes()).decode()


# ---------------------------------------------------------------- TV

def tv_status() -> dict:
    paired = cli.TOKEN.exists()  # faux tant que la TV n'a jamais autorisé l'app
    try:
        host = cli.resolve_host(SimpleNamespace(host=None))
        return {"online": True, "paired": paired, "host": host, "name": cli.tv_name(cli.check_reachable(host))}
    except cli.Fail as e:
        return {"online": False, "paired": paired, "error": str(e), "choose": e.code == cli.EXIT_CONFIG}


def tv_frames() -> dict:
    """Les The Frame présentes sur le réseau, pour en choisir une ; `paired` marque celle déjà connectée."""
    mine = cli.load_manifest().get("tv_id") if cli.TOKEN.exists() else None
    return {"paired": bool(mine), "frames": [{**f, "paired": f["id"] == mine} for f in cli.frames()]}


def local_address(host: str) -> str:
    """Une adresse saisie à la main doit être une adresse IP du réseau local : l'app ne parle à rien d'autre."""
    try:
        ip = ipaddress.ip_address(str(host).strip())
    except ValueError:
        raise cli.Fail(cli.EXIT_CONFIG, "Adresse invalide : attends quelque chose comme 192.168.1.20.")
    if not ip.is_private or ip.is_loopback or ip.is_unspecified:
        raise cli.Fail(cli.EXIT_CONFIG, "Cette adresse n'est pas sur ton réseau local.")
    return str(ip)


def tv_use(host: str) -> dict:
    """Adresse saisie à la main, quand la découverte ne trouve pas la TV (réseau qui filtre le multicast)."""
    host = local_address(host)
    info = cli.check_reachable(host)
    if info["device"].get("FrameTVSupport") != "true":
        raise cli.Fail(cli.EXIT_CONFIG, "Cet appareil n'est pas une The Frame.")
    m = cli.load_manifest()
    if cli.TOKEN.exists() and m.get("tv_id") and cli.tv_id(info) != m["tv_id"]:
        raise cli.Fail(cli.EXIT_UNAUTHORIZED, "Cette télé n'est pas celle qui est connectée. Oublie d'abord la télé actuelle.")
    m["last_host"] = host
    cli.save_manifest(m)
    return {"host": host, "name": cli.tv_name(info), "paired": cli.TOKEN.exists()}


@locked
def tv_forget() -> dict:
    """Oublie la TV connectée (autorisation et suivi de ses images) pour en connecter une autre.
    Rien n'est supprimé sur la TV ni dans la bibliothèque."""
    cli.TOKEN.unlink(missing_ok=True)
    cli.save_manifest({"images": {}})
    db = load()
    db["active"] = None
    save(db)
    return {}


def pair(progress=lambda **kw: None, host: str | None = None) -> dict:
    """Première connexion : trouve la TV, puis lui fait afficher la demande d'autorisation (30 s pour accepter)."""
    progress(step="find")
    try:
        host = local_address(host) if host else cli.resolve_host(SimpleNamespace(host=None))
        name = cli.tv_name(cli.check_reachable(host))
    except cli.Fail as e:
        if e.code == cli.EXIT_CONFIG:  # plusieurs télés, ou adresse refusée : le message dit quoi faire
            raise
        raise cli.Fail(cli.EXIT_UNREACHABLE, "Télé introuvable. Vérifie qu'elle est allumée (le mode Art suffit) "
                       "et que cet appareil est sur le même réseau qu'elle.")
    progress(step="allow", name=name)
    try:
        cli.connect(host)
    except cli.Fail as e:
        if e.code != cli.EXIT_UNAUTHORIZED:
            raise
        raise cli.Fail(e.code, "La télé n'a pas donné son autorisation : demande refusée, ou restée sans réponse "
                       "plus de 30 secondes. Si tu as refusé par erreur, va sur la télé dans Paramètres > Connexion > "
                       "Gestionnaire de périphériques externes > Liste des appareils, et autorise « FrameArt ».")
    return {"name": name, "host": host}


def push(pid: str, allow_delete_foreign: bool, progress=lambda **kw: None, *, shuffle=None, interval=None) -> dict:
    """Rend « Mes photos » identique à la playlist, puis lance le diaporama de la TV.

    shuffle, interval : réglages d'une période programmée ; sinon ceux de la playlist.
    Retourne {"needs_confirm": [...]} sans rien modifier si des photos non gérées par l'app
    devraient être supprimées et que l'utilisateur ne l'a pas encore accepté.
    """
    pl = get(load(), pid)
    if not pl["photos"]:
        raise cli.Fail(cli.EXIT_CONFIG, "La playlist est vide.")
    # progress(step=…, done=…, total=…, sha=…) : étapes connect, scan, upload, clean, slideshow
    progress(step="connect")
    art = cli.connect(cli.resolve_host(SimpleNamespace(host=None)))
    progress(step="scan")
    m = cli.load_manifest()
    on_tv = [i["content_id"] for i in cli.retry(lambda: art.available(cli.MY_PHOTOS), "liste des images")]
    # à nous : ce que les playlists ont envoyé, et les photos de celle-ci. Les images de l'ancien mode
    # par périodes (`frame-art sync`, retiré) comptent comme étrangères : jamais retirées sans accord.
    managed = {v["content_id"] for sha, v in m["images"].items()
               if str(v.get("file", "")).startswith("playlist:") or sha in pl["photos"]}
    foreign = [c for c in on_tv if c not in managed]
    if foreign and not allow_delete_foreign:
        return {"needs_confirm": foreign}

    t0 = time.time()
    have = {sha: m["images"][sha]["content_id"] for sha in pl["photos"]
            if sha in m["images"] and m["images"][sha]["content_id"] in on_tv}
    missing = [sha for sha in dict.fromkeys(pl["photos"]) if sha not in have]
    attempts = 0

    def send(data):
        nonlocal attempts
        attempts += 1
        return art.upload(data, file_type="jpg", matte="none", portrait_matte="none")
    for n, sha in enumerate(missing):
        progress(step="upload", done=n, total=len(missing), sha=sha)
        data = (PHOTOS / f"{sha}.jpg").read_bytes()
        cid = cli.retry(lambda: send(data), "upload", tries=4)
        m["images"][sha] = {"content_id": cid, "file": f"playlist:{pl['name']}", "uploaded": time.strftime("%Y-%m-%dT%H:%M:%S")}
        cli.save_manifest(m)  # une coupure en cours d'envoi ne fait rien ré-uploader
        have[sha] = cid
    progress(step="upload", done=len(missing), total=len(missing))
    if attempts > len(missing):
        # Un envoi a été réessayé : la TV a pu garder la photo du premier essai, dont la réponse s'est perdue.
        # Ces copies apparues pendant l'envoi partent au nettoyage ; sinon elles passeraient pour des photos
        # étrangères et bloqueraient la programmation.
        # shortcut: une photo ajoutée depuis le téléphone pendant ces mêmes minutes partirait aussi.
        now = [i["content_id"] for i in cli.retry(lambda: art.available(cli.MY_PHOTOS), "liste des images")]
        on_tv += [c for c in now if c not in on_tv and c not in have.values()]
    cids, uploads = [have[sha] for sha in pl["photos"]], len(missing)

    stale = [c for c in on_tv if c not in cids]
    progress(step="clean", total=len(stale))
    if stale:
        cli.retry(lambda: art.delete_list(stale), "suppression")
        m["images"] = {k: v for k, v in m["images"].items() if v["content_id"] not in stale}
        cli.save_manifest(m)

    progress(step="slideshow")
    shuffle = pl["shuffle"] if shuffle is None else shuffle
    interval = pl["interval"] if interval is None else interval
    s = start_slideshow(art, cids, interval, shuffle)

    mark_active(pid)
    want = "shuffleslideshow" if shuffle else "slideshow"
    return {"uploads": uploads, "removed": len(stale), "count": len(cids), "seconds": round(time.time() - t0, 1),
            "slideshow": {"value": s.get("value"), "type": s.get("type")},
            "mismatch": s.get("type") != want or s.get("value") != str(interval)}


@locked
def mark_active(pid: str) -> None:
    """Relit le fichier avant d'écrire : l'envoi a duré des minutes, des playlists ont pu changer entre-temps."""
    db = load()
    db["active"], db["pushed_at"] = pid, time.strftime("%Y-%m-%d %H:%M")
    save(db)


def start_slideshow(art, cids: list[str], interval: int, shuffle: bool) -> dict:
    """Constaté sur The Frame 2025 : select_image coupe le diaporama, et un réglage envoyé juste
    après une sélection peut être appliqué sans le mode aléatoire. On ne sélectionne donc que si
    l'image affichée n'est pas dans la playlist, puis on relit et on réessaie le réglage."""
    current = cli.retry(art.get_current, "image courante").get("content_id")
    if current not in cids:
        cli.retry(lambda: art.select_image(cids[0], show=True), "sélection")
        time.sleep(2)
    want = ("shuffleslideshow" if shuffle else "slideshow", str(interval))
    s: dict = {}
    for attempt in range(3):
        cli.retry(lambda: art.set_slideshow_status(interval, shuffle, category_id=cli.MY_PHOTOS), "diaporama")
        time.sleep(1 + attempt)
        s = cli.retry(art.get_slideshow_status, "état du diaporama")
        if (s.get("type"), s.get("value")) == want:
            break
    return s
