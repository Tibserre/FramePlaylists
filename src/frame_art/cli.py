"""frame-art : gère les images du mode Art d'une Samsung The Frame par périodes."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
import warnings
from pathlib import Path

warnings.simplefilter("ignore")  # certificat auto-signé de la TV (urllib3 InsecureRequestWarning)

from PIL import Image, ImageOps  # noqa: E402
from samsungtvws import SamsungTVWS, exceptions  # noqa: E402
from websocket import WebSocketException  # noqa: E402

STATE_DIR = Path(os.environ.get("FRAME_ART_HOME", "~/.config/frame-art")).expanduser()
TOKEN = STATE_DIR / "token"
MANIFEST = STATE_DIR / "manifest.json"
MY_PHOTOS = "MY-C0002"
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff", ".bmp", ".gif"}
MAX_W, MAX_H = 3840, 2160  # dalle 4K : au-delà, la TV redimensionne de toute façon
CLIENT_NAME = "FrameArt"

# codes de sortie
EXIT_CONFIG, EXIT_UNREACHABLE, EXIT_UNAUTHORIZED, EXIT_API = 2, 3, 4, 5


class Fail(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- découverte

def ssdp_discover(timeout: float = 3) -> list[str]:
    msg = (
        "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
        "MX: 2\r\nST: urn:samsung.com:device:RemoteControlReceiver:1\r\n\r\n"
    ).encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    found: list[str] = []
    try:
        # force l'interface LAN : sinon macOS peut router le multicast vers un VPN (EHOSTUNREACH)
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))  # aucune donnée envoyée, sert à connaître l'IP locale
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(probe.getsockname()[0]))
        probe.close()
        s.sendto(msg, ("239.255.255.250", 1900))
        while True:
            _, (ip, _) = s.recvfrom(4096)
            if ip not in found:
                found.append(ip)
    except (socket.timeout, OSError):
        return found
    finally:
        s.close()


def _dns_sd(*args: str, secs: float = 2.5) -> str:
    p = subprocess.Popen(["dns-sd", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        return p.communicate(timeout=secs)[0]
    except subprocess.TimeoutExpired:  # dns-sd ne s'arrête jamais seul
        p.kill()
        return p.communicate()[0]


MDNS_FIRMWARE: dict[str, str] = {}


def mdns_discover() -> list[str]:
    """Via mDNSResponder (dns-sd, macOS) : marche même quand le multicast est filtré pour Python."""
    if not shutil.which("dns-sd"):
        return []
    ips: list[str] = []
    names = [ln.split("_airplay._tcp.", 1)[1].strip() for ln in _dns_sd("-B", "_airplay._tcp", "local.").splitlines()
             if " Add " in ln and "_airplay._tcp." in ln]
    for name in names:
        out = _dns_sd("-L", name, "_airplay._tcp", "local.", secs=1.5)
        m = re.search(r"can be reached at (\S+?)\.?:\d+", out)
        if not m or "manufacturer=Samsung" not in out:
            continue
        for ln in _dns_sd("-G", "v4", m.group(1), secs=1.5).splitlines():
            ip = re.search(r"\s(\d+\.\d+\.\d+\.\d+)\s", ln)
            if ip and ip.group(1) not in ips:
                ips.append(ip.group(1))
                fv = re.search(r"\bfv=(\S+)", out)
                if fv:
                    MDNS_FIRMWARE[ip.group(1)] = fv.group(1)
    return ips


def device_info(host: str, timeout: float = 4) -> dict:
    with urllib.request.urlopen(f"http://{host}:8001/api/v2/", timeout=timeout) as r:
        return json.load(r)


def tv_id(info: dict) -> str:
    return info["device"].get("duid") or info.get("id")


def tv_name(info: dict) -> str:
    return info["device"].get("name", "").replace("&quot;", '"')


def frames() -> list[dict]:
    """Toutes les The Frame qui répondent sur le réseau local."""
    out = []
    for ip in ssdp_discover() or mdns_discover():
        try:
            info = device_info(ip)
        except Exception:
            continue
        if info["device"].get("FrameTVSupport") == "true":
            out.append({"host": ip, "id": tv_id(info), "name": tv_name(info)})
    return out


def resolve_host(args) -> str:
    """Adresse de la TV. Une fois appairée, la TV est reconnue par son identifiant, pas par son adresse :
    si l'adresse a changé (ou a été reprise par un autre appareil), on la retrouve par une découverte."""
    if args.host:
        return args.host
    if os.environ.get("FRAME_HOST"):
        return os.environ["FRAME_HOST"]
    m = load_manifest()
    cached, paired = m.get("last_host"), m.get("tv_id")
    if cached:
        try:
            if not paired or tv_id(device_info(cached, timeout=2)) == paired:
                return cached
            log(f"(l'adresse {cached} est maintenant celle d'un autre appareil, découverte…)")
        except Exception:
            log(f"(dernier hôte connu {cached} muet, découverte…)")
    found = frames()
    mine = [f for f in found if f["id"] == paired] if paired else found
    if len(mine) == 1:
        return mine[0]["host"]
    listing = ", ".join(f"{f['name']} ({f['host']})" for f in found)
    if mine:
        raise Fail(EXIT_CONFIG, f"Plusieurs The Frame trouvées : {listing}. Choisis-en une (--host IP).")
    if found:
        raise Fail(EXIT_UNREACHABLE, f"La TV appairée ne répond pas. Autre The Frame trouvée : {listing}. "
                   "Allume la TV appairée, ou oublie-la pour en connecter une autre.")
    if cached:
        # constaté : en veille, la TV répond au ping et garde AirPlay (7000) mais ferme 8001/8002
        raise Fail(EXIT_UNREACHABLE, f"TV {cached} injoignable : en veille ou éteinte ? Allume-la "
                   "(mode Art suffit). Si son IP a changé, utilise --host IP.")
    raise Fail(EXIT_UNREACHABLE, "Aucune The Frame trouvée (SSDP + mDNS). Utilise --host IP.")


# ---------------------------------------------------------------- connexion

def retry(fn, what: str, tries: int = 3, base: float = 2.0):
    """Back-off exponentiel sur les erreurs transitoires (TV qui se réveille, quota, timeout)."""
    for attempt in range(1, tries + 1):
        try:
            return fn()
        except exceptions.UnauthorizedError:
            raise
        except exceptions.ConnectionFailure as e:
            # ms.channel.timeOut = la TV a affiché une demande d'autorisation restée sans réponse :
            # réessayer ouvrirait une nouvelle fenêtre sur la TV, donc on s'arrête.
            if "ms.channel.timeOut" in str(e):
                raise Fail(EXIT_UNAUTHORIZED, f"La TV ne reconnaît pas le token (demande d'autorisation affichée, "
                           f"sans réponse). Supprime {TOKEN} puis lance `frame-art pair` devant la TV.")
            if attempt == tries:
                raise Fail(EXIT_API, f"{what} : échec après {tries} essais ({e})")
            time.sleep(base ** attempt)
        except (exceptions.ResponseError, WebSocketException, OSError, TimeoutError) as e:
            if attempt == tries:
                raise Fail(EXIT_API, f"{what} : échec après {tries} essais ({type(e).__name__}: {e})")
            wait = base ** attempt
            log(f"  {what} : {type(e).__name__}: {e} → nouvel essai dans {wait:.0f}s")
            time.sleep(wait)


def check_reachable(host: str) -> dict:
    try:
        info = device_info(host)
    except Exception as e:
        raise Fail(EXIT_UNREACHABLE, f"TV injoignable sur {host}:8001 ({type(e).__name__}: {e}). "
                   "TV éteinte (veille profonde), mauvaise IP ou autre réseau ?")
    if info["device"].get("PowerState") not in (None, "on"):
        raise Fail(EXIT_UNREACHABLE, f"TV en veille (PowerState={info['device']['PowerState']}).")
    return info


def pair(host: str, timeout: float = 60) -> None:
    """Ouvre le canal télécommande : la TV affiche la demande d'autorisation et renvoie un token."""
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    log("Appairage : accepte la demande « FrameArt » sur la TV…")
    tv = SamsungTVWS(host, port=8002, token_file=str(TOKEN), timeout=timeout, name=CLIENT_NAME)
    try:
        tv.open()
    except exceptions.UnauthorizedError:
        raise Fail(EXIT_UNAUTHORIZED, "Autorisation refusée sur la TV. Réessaie `frame-art pair`, ou va dans "
                   "Paramètres > Connexion > Gestion des appareils externes pour débloquer FrameArt.")
    except Exception as e:
        raise Fail(EXIT_UNAUTHORIZED, f"Pas de réponse à la demande d'appairage ({type(e).__name__}: {e}).")
    finally:
        tv.close()
    if not TOKEN.exists():
        raise Fail(EXIT_UNAUTHORIZED, "La TV n'a pas renvoyé de token.")
    TOKEN.chmod(0o600)
    log(f"Token enregistré dans {TOKEN} (600).")


def check_identity(info: dict) -> None:
    """Le token n'est envoyé qu'à la TV appairée : son duid est mémorisé au premier contact."""
    m = load_manifest()
    found = tv_id(info)
    if m.get("tv_id") and found != m["tv_id"]:
        raise Fail(EXIT_UNAUTHORIZED, f"L'appareil trouvé ({found}) n'est pas la TV appairée ({m['tv_id']}) : "
                   f"token non envoyé. Si tu as changé de TV, supprime {STATE_DIR} puis `frame-art pair`.")
    if not m.get("tv_id"):
        m["tv_id"] = found
        save_manifest(m)


def connect(host: str):
    check_identity(check_reachable(host))
    if not TOKEN.exists():
        pair(host)
    TOKEN.chmod(0o600)
    if not TOKEN.read_text(encoding="utf-8").strip().isdigit():  # tokens Samsung : numériques ; évite une demande d'autorisation inutile
        raise Fail(EXIT_UNAUTHORIZED, f"Token corrompu dans {TOKEN}. Supprime-le puis lance `frame-art pair` devant la TV.")
    # > 30 s : la TV doit pouvoir répondre ms.channel.timeOut avant nous (sinon on relance une 2e demande)
    tv = SamsungTVWS(host, port=8002, token_file=str(TOKEN), timeout=40, name=CLIENT_NAME)
    art = tv.art()
    try:
        retry(art.get_api_version, "connexion API Art")
    except exceptions.UnauthorizedError:
        raise Fail(EXIT_UNAUTHORIZED, f"Token refusé par la TV. Supprime {TOKEN} puis `frame-art pair`.")
    m = load_manifest()
    m["last_host"] = host
    save_manifest(m)
    return art


# ---------------------------------------------------------------- config / manifeste

def load_config(path: Path) -> dict:
    try:
        cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Fail(EXIT_CONFIG, f"Config introuvable : {path}")
    except tomllib.TOMLDecodeError as e:
        raise Fail(EXIT_CONFIG, f"Config invalide : {e}")
    base = path.parent
    periods = []
    for p in cfg.get("period", []):
        try:
            periods.append({**p, "from": dt.date.fromisoformat(str(p["from"])),
                            "to": dt.date.fromisoformat(str(p["to"])), "folder": base / p["folder"]})
        except (KeyError, ValueError) as e:
            raise Fail(EXIT_CONFIG, f"Période invalide {p.get('name', '?')} : {e}")
    if "default" not in cfg:
        raise Fail(EXIT_CONFIG, "Section [default] manquante (période de repli).")
    default = {"name": "default", **cfg["default"], "folder": base / cfg["default"]["folder"]}
    for p in periods + [default]:
        if p.get("mode", "rotate") not in ("fixed", "rotate"):
            raise Fail(EXIT_CONFIG, f"mode doit valoir fixed ou rotate (période {p['name']})")
    return {"periods": periods, "default": default, "host": cfg.get("host")}


def today() -> dt.date:
    return dt.date.fromisoformat(os.environ["FRAME_ART_DATE"]) if os.environ.get("FRAME_ART_DATE") else dt.date.today()


def active_period(cfg: dict, today: dt.date) -> dict:
    for p in cfg["periods"]:
        if p["from"] <= today <= p["to"]:
            return p
    return cfg["default"]


def load_manifest() -> dict:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"images": {}}


def save_private_json(path: Path, data) -> None:
    """Écrit un fichier de secrets (clés, mot de passe haché) : créé lisible par l'utilisateur seul, écriture atomique."""
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    tmp.replace(path)


def save_manifest(m: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(MANIFEST)  # écriture atomique


def period_files(period: dict) -> list[Path]:
    folder = period["folder"]
    if not folder.is_dir():
        raise Fail(EXIT_CONFIG, f"Dossier introuvable pour la période {period['name']} : {folder}")
    files = sorted(f for f in folder.iterdir() if f.suffix.lower() in IMG_EXT)
    if not files:
        raise Fail(EXIT_CONFIG, f"Aucune image dans {folder}")
    return files


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def to_jpeg(path: Path) -> bytes:
    """JPEG tel quel s'il tient en 4K, sinon conversion/redimensionnement Pillow."""
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        # 0x0112 : rotation EXIF. Gardée telle quelle, la photo serait couchée là où la note n'est pas lue (vignettes).
        if im.format == "JPEG" and im.width <= MAX_W and im.height <= MAX_H and im.getexif().get(0x0112, 1) == 1:
            return raw
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((MAX_W, MAX_H), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        return buf.getvalue()


# ---------------------------------------------------------------- commandes

def select(art, cid: str) -> None:
    """Sur The Frame 2025 (constaté) : select_image coupe le diaporama, et le réactiver
    ré-affiche l'image où le diaporama s'était arrêté. On ne le rétablit donc pas :
    frame-art pilote l'affichage (rotate via launchd)."""
    s = retry(art.get_slideshow_status, "état du diaporama")
    retry(lambda: art.select_image(cid, show=True), "sélection")
    if s.get("value") not in (None, "", "off", "0"):
        log(f"  diaporama TV désactivé par la sélection (était : {s['value']} min, {s.get('category_id')})")


def cmd_doctor(args, cfg_path: Path) -> int:
    host = resolve_host(args)
    log(f"Hôte            : {host}")
    info = check_reachable(host)
    d = info["device"]
    log(f"Modèle          : {d.get('modelName')} ({d.get('model')}), Tizen API {info.get('version')}")
    fw = d.get("firmwareVersion")
    if fw in (None, "Unknown"):
        fw = MDNS_FIRMWARE.get(host) or (mdns_discover() and MDNS_FIRMWARE.get(host)) or fw
    log(f"Firmware        : {fw}")
    log(f"Frame / état    : FrameTVSupport={d.get('FrameTVSupport')} PowerState={d.get('PowerState')}")
    log(f"Token           : {'présent (' + oct(TOKEN.stat().st_mode & 0o777) + ')' if TOKEN.exists() else 'absent → frame-art pair'}")
    # le canal art-app répond sans token sur ce modèle : le doctor reste utilisable avant appairage
    art = SamsungTVWS(host, port=8002, token_file=str(TOKEN) if TOKEN.exists() else None,
                      timeout=20, name=CLIENT_NAME).art()
    try:
        log(f"API Art         : {retry(art.get_api_version, 'API Art')}")
        log(f"Mode Art        : {art.get_artmode()}")
        items = retry(art.available, "liste des images")
        mine = [i for i in items if i.get("category_id") == MY_PHOTOS]
        log(f"Images          : {len(items)} au total, {len(mine)} dans Mes photos ({MY_PHOTOS})")
        log(f"Image affichée  : {art.get_current().get('content_id')}")
        s = art.get_slideshow_status()
        on = s.get("value") not in (None, "off", "0")
        log(f"Diaporama       : {'actif' if on else 'désactivé'} ({s.get('type')}, {s.get('value')} min, {s.get('category_id')})")
    except exceptions.UnauthorizedError:
        raise Fail(EXIT_UNAUTHORIZED, f"Token refusé par la TV. Supprime {TOKEN} puis `frame-art pair`.")
    if cfg_path.exists():
        cfg = load_config(cfg_path)
        log(f"Période active  : {active_period(cfg, today())['name']}")
    return 0


def cmd_pair(args, cfg_path: Path) -> int:
    host = resolve_host(args)
    check_identity(check_reachable(host))
    pair(host)
    return 0


def plan(cfg_path: Path):
    cfg = load_config(cfg_path)
    period = active_period(cfg, today())
    entries = [(f, sha256(f)) for f in period_files(period)]
    return period, entries


def cmd_sync(args, cfg_path: Path) -> int:
    period, entries = plan(cfg_path)
    host = resolve_host(args)
    art = connect(host)
    m = load_manifest()
    on_tv = {i["content_id"] for i in retry(art.available, "liste des images")}
    log(f"Période active : {period['name']} ({period.get('mode', 'rotate')}, {len(entries)} images, {period['folder']})")

    cids, uploads = [], 0
    for f, h in entries:
        known = m["images"].get(h)
        if known and known["content_id"] in on_tv:
            log(f"  = {f.name} déjà sur la TV ({known['content_id']})")
            cids.append(known["content_id"])
            continue
        if args.dry_run:
            log(f"  + {f.name} serait uploadée")
            cids.append(None)
            continue
        data = to_jpeg(f)
        t = time.time()
        cid = retry(lambda: art.upload(data, file_type="jpg", matte="none", portrait_matte="none"),
                    f"upload {f.name}", tries=4)
        uploads += 1
        log(f"  + {f.name} uploadée → {cid} ({len(data) // 1024} Kio, {time.time() - t:.1f}s)")
        m["images"][h] = {"content_id": cid, "file": str(f), "uploaded": dt.datetime.now().isoformat(timespec="seconds")}
        save_manifest(m)  # sauvegarde à chaque upload : une coupure ne fait rien réuploader
        cids.append(cid)

    period_cids = [c for c in cids if c]
    current = retry(art.get_current, "image courante").get("content_id")
    if current in period_cids:
        log(f"Image affichée {current} appartient déjà à la période : pas de re-sélection.")
    elif args.dry_run:
        log(f"Sélectionnerait la première image de la période (affichée actuellement : {current}).")
    else:
        select(art, cids[0])
        log(f"Sélection de {cids[0]} ({entries[0][0].name}).")
    m.setdefault("selected", {})["period"] = period["name"]

    if args.prune:
        keep = set(period_cids)
        # les photos envoyées par les playlists de l'app ne sont pas à nous
        mine = {v["content_id"]: k for k, v in m["images"].items() if not str(v.get("file", "")).startswith("playlist:")}
        stale = sorted(c for c in on_tv if c in mine and c not in keep)
        for c in stale:
            if args.dry_run:
                log(f"  - {c} serait supprimée (hors période)")
            else:
                retry(lambda: art.delete(c), f"suppression {c}")
                m["images"].pop(mine[c], None)
                log(f"  - {c} supprimée (hors période)")
        if not stale:
            log("Prune : rien à supprimer.")
    if not args.dry_run:
        save_manifest(m)
    log(f"Terminé : {uploads} upload(s){' (dry-run)' if args.dry_run else ''}.")
    return 0


def cmd_rotate(args, cfg_path: Path) -> int:
    period, entries = plan(cfg_path)
    if period.get("mode", "rotate") == "fixed":
        log(f"Période {period['name']} en mode fixed : rien à faire.")
        return 0
    m = load_manifest()
    cids = [m["images"][h]["content_id"] for _, h in entries if h in m["images"]]
    if not cids:
        raise Fail(EXIT_CONFIG, "Aucune image de la période sur la TV : lance `frame-art sync` d'abord.")
    art = connect(resolve_host(args))
    current = retry(art.get_current, "image courante").get("content_id")
    nxt = cids[(cids.index(current) + 1) % len(cids)] if current in cids else cids[0]
    if nxt == current:
        log(f"Une seule image dans la période ({current}) : rien à changer.")
        return 0
    select(art, nxt)
    log(f"Rotation : {current} → {nxt}")
    return 0


def cmd_list(args, cfg_path: Path) -> int:
    cfg = load_config(cfg_path)
    day = today()
    active = active_period(cfg, day)
    art = connect(resolve_host(args))
    items = {i["content_id"]: i for i in retry(art.available, "liste des images")}
    current = art.get_current().get("content_id")
    m = load_manifest()
    by_hash = m["images"]
    log(f"{'':2}{'content_id':<11}{'période':<16}{'fichier'}")
    shown = set()
    for p in cfg["periods"] + [cfg["default"]]:
        if not p["folder"].is_dir():
            continue
        for f in sorted(x for x in p["folder"].iterdir() if x.suffix.lower() in IMG_EXT):
            rec = by_hash.get(sha256(f))
            cid = rec["content_id"] if rec and rec["content_id"] in items else "—"
            mark = "▶ " if cid == current else "  "
            tag = p["name"] + (" *" if p is active else "")
            log(f"{mark}{cid:<11}{tag:<16}{f.name}")
            shown.add(cid)
    others = [c for c, i in items.items() if c not in shown and i.get("category_id") == MY_PHOTOS]
    log(f"(* = période active. Autres images dans Mes photos, non gérées : {len(others)}"
        + (f", dont l'affichée {current}" if current in others else "") + ")")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="frame-art", description=__doc__)
    ap.add_argument("--host", help="IP de la TV (sinon FRAME_HOST, découverte SSDP, puis dernier hôte connu)")
    ap.add_argument("--config", default="frame.toml", help="chemin de frame.toml (défaut : ./frame.toml)")
    ap.add_argument("--date", help="simule une autre date du jour (AAAA-MM-JJ) pour tester les périodes")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="diagnostic : IP, API Art, mode Art, firmware, nombre d'images")
    sub.add_parser("pair", help="appairage (demande d'autorisation sur la TV)")
    s = sub.add_parser("sync", help="rend la TV conforme à la période active")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--prune", action="store_true", help="supprime les images uploadées par frame-art hors période")
    sub.add_parser("rotate", help="affiche l'image suivante de la période")
    sub.add_parser("list", help="images, content_id, période")
    s = sub.add_parser("serve", help="mode serveur : l'interface sur le réseau local, protégée par mot de passe")
    s.add_argument("--bind", help="adresse IP locale d'écoute (défaut : celle de cette machine sur le réseau)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--cert", help="certificat TLS (PEM) pour servir en HTTPS")
    s.add_argument("--key", help="clé privée du certificat")
    s.add_argument("--allow-host", action="append", help="nom supplémentaire sous lequel le serveur est joint (ex. frame.maison)")
    s.add_argument("--reset-password", action="store_true", help="génère un nouveau mot de passe")
    args = ap.parse_args(argv)
    if args.date:
        os.environ["FRAME_ART_DATE"] = args.date
    cfg_path = Path(args.config).expanduser().resolve()
    if not args.host and cfg_path.exists():
        try:
            args.host = tomllib.loads(cfg_path.read_text(encoding="utf-8")).get("host") or None
        except tomllib.TOMLDecodeError:
            pass
    try:
        if args.cmd == "serve":
            from frame_art import server  # import tardif : le serveur n'est pas chargé pour les autres commandes
            return server.serve(args)
        return {"doctor": cmd_doctor, "pair": cmd_pair, "sync": cmd_sync,
                "rotate": cmd_rotate, "list": cmd_list}[args.cmd](args, cfg_path)
    except Fail as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return e.code
    except exceptions.UnauthorizedError:
        print(f"Erreur : token refusé par la TV. Supprime {TOKEN} puis `frame-art pair`.", file=sys.stderr)
        return EXIT_UNAUTHORIZED


if __name__ == "__main__":
    sys.exit(main())
