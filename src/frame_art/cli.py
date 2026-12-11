"""frame-art : diagnostic, appairage et mode serveur de Frame Playlists pour une Samsung The Frame."""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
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

def cmd_doctor(args) -> int:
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
    return 0


def cmd_pair(args) -> int:
    host = resolve_host(args)
    check_identity(check_reachable(host))
    pair(host)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="frame-art", description=__doc__)
    ap.add_argument("--host", help="IP de la TV (sinon FRAME_HOST, découverte SSDP, puis dernier hôte connu)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="diagnostic : IP, API Art, mode Art, firmware, nombre d'images")
    sub.add_parser("pair", help="appairage (demande d'autorisation sur la TV)")
    s = sub.add_parser("serve", help="mode serveur : l'interface sur le réseau local, protégée par mot de passe")
    s.add_argument("--bind", help="adresse IP locale d'écoute (défaut : celle de cette machine sur le réseau)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--cert", help="certificat TLS (PEM) pour servir en HTTPS")
    s.add_argument("--key", help="clé privée du certificat")
    s.add_argument("--allow-host", action="append", help="nom supplémentaire sous lequel le serveur est joint (ex. frame.maison)")
    s.add_argument("--reset-password", action="store_true", help="génère un nouveau mot de passe")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "serve":
            from frame_art import server  # import tardif : le serveur n'est pas chargé pour les autres commandes
            return server.serve(args)
        return {"doctor": cmd_doctor, "pair": cmd_pair}[args.cmd](args)
    except Fail as e:
        print(f"Erreur : {e}", file=sys.stderr)
        return e.code
    except exceptions.UnauthorizedError:
        print(f"Erreur : token refusé par la TV. Supprime {TOKEN} puis `frame-art pair`.", file=sys.stderr)
        return EXIT_UNAUTHORIZED


if __name__ == "__main__":
    sys.exit(main())
