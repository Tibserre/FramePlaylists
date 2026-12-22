"""Mode serveur : la même interface, servie sur le réseau local (Raspberry Pi, NAS, vieux Mac).

    frame-art serve            puis ouvre l'adresse affichée depuis un autre appareil du réseau

Le serveur n'utilise que la bibliothèque standard. Ce qui le protège :
- il n'écoute que sur une adresse du réseau local et refuse les clients qui n'en viennent pas ;
- mot de passe obligatoire, généré au premier lancement, stocké haché (scrypt) ; essais limités ;
- session par cookie HttpOnly SameSite=Strict ;
- en-tête Host vérifié (contre le DNS rebinding), Origin vérifié et en-tête maison exigé sur chaque
  requête qui agit (contre un site web qui tenterait de piloter le serveur depuis ton navigateur) ;
- seules les fonctions listées dans ALLOWED sont appelables ; taille des envois bornée.

Limite connue : sans --cert/--key, le trafic est en HTTP. Sur un réseau que tu ne maîtrises pas, quelqu'un
qui écoute peut lire le mot de passe : fournis un certificat, ou garde le serveur sur ton réseau domestique.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import http.cookies
import http.server
import ipaddress
import json
import re
import secrets
import socket
import ssl
import threading
import time

from frame_art import app, cli, playlists as P

CONFIG = cli.STATE_DIR / "server.json"
PORT = 8765
MAX_BODY = 64 * 1024 * 1024    # une photo de 45 Mo encodée en base64 : seulement pour import_data, une fois connecté
SMALL_BODY = 64 * 1024         # toutes les autres requêtes, dont la connexion
MAX_CLIENTS = 32               # connexions traitées en même temps
MAX_PER_CLIENT = 8             # dont par appareil : un seul appareil ne peut pas occuper toutes les places
SESSION_SECONDS = 30 * 86400
MAX_FAILS, LOCK_SECONDS = 5, 15 * 60
MAX_RULES = 20
HEADER = "FramePlaylists"      # un formulaire ou une image d'un autre site ne peut pas ajouter cet en-tête
COOKIE = "fp_session"
ALLOWED = frozenset({
    "state", "playlist", "create", "update", "delete", "import_data", "append_photos", "remove_photo",
    "museum_facets", "museum_search", "museum_preview", "import_work",
    "tv_status", "tv_frames", "tv_use", "tv_forget", "get_progress", "push", "pair",
    "about", "set_lang", "seen", "services", "museum_photos", "set_key", "schedule_get", "schedule_set",
})  # absents exprès : sélecteur de fichiers, mises à jour et ouverture de navigateur n'ont pas de sens à distance
MD = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
RETRY = 600  # secondes avant de retenter un envoi programmé qui a échoué
LOGIN = """<!doctype html><html lang="fr"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Frame Playlists</title>
<style>body{font:15px -apple-system,system-ui,sans-serif;background:#f3f1f6;color:#16151a;display:grid;place-items:center;min-height:100vh;margin:0}
form{background:#fff;padding:28px;border-radius:22px;width:min(340px,calc(100vw - 40px));box-shadow:0 14px 40px rgba(22,21,26,.12)}
h1{font-size:20px;margin:0 0 4px}p{color:#6b6975;margin:0 0 16px}label{display:block;font-size:13px;margin-bottom:6px}
input,button{font:inherit;width:100%;box-sizing:border-box;border-radius:12px;padding:10px 12px}
input{border:1px solid #dcd9e3;margin-bottom:12px}button{border:none;background:#16151a;color:#fff;font-weight:600;cursor:pointer}
#err{color:#c0392b;min-height:18px;font-size:13px;margin:10px 0 0}</style>
<form><h1>Frame Playlists</h1><p>Le mot de passe est affiché dans le terminal du serveur à son premier lancement.</p>
<label for="pw">Mot de passe</label><input id="pw" type="password" autocomplete="current-password" autofocus required>
<button>Entrer</button><p id="err" role="alert"></p></form>
<script>document.querySelector("form").onsubmit = async (e) => {
  e.preventDefault();
  const r = await fetch("/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "FramePlaylists" },
    body: JSON.stringify({ password: document.getElementById("pw").value }) });
  if (r.ok) location.reload(); else document.getElementById("err").textContent = (await r.json().catch(() => ({}))).error || "Connexion impossible.";
};</script></html>"""
SHIM = """<script>
// Mode serveur : l'interface parle au serveur par HTTP au lieu du pont de l'app de bureau.
window.FRAME_SERVER = true;
window.pywebview = { api: new Proxy({}, { get: (_, name) => async (...args) => {
  const r = await fetch("/api/" + name, { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "FramePlaylists" }, body: JSON.stringify(args) });
  if (r.status === 401) { location.reload(); throw new Error("Session expirée"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "Erreur " + r.status);
  return r.json();
} }) };
window.dispatchEvent(new Event("pywebviewready"));
</script>"""


def csp(html: str) -> str:
    """Seuls les scripts présents dans la page servie peuvent s'exécuter (empreinte de chacun), rien d'extérieur."""
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'"
                      for s in re.findall(r"<script>(.*?)</script>", html, re.S))
    return (f"default-src 'none'; script-src {hashes}; style-src 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


def load_config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def set_password() -> str:
    """Nouveau mot de passe aléatoire (96 bits). Seule son empreinte est gardée : il n'est affiché qu'une fois."""
    password, salt = secrets.token_urlsafe(12), secrets.token_bytes(16)
    cfg = load_config()
    cfg["password"] = {"salt": salt.hex(), "hash": scrypt(password, salt).hex()}
    cli.save_private_json(CONFIG, cfg)
    return password


def check_password(password) -> bool:
    saved = load_config().get("password")
    if not saved or not isinstance(password, str) or len(password) > 200:
        return False
    return hmac.compare_digest(scrypt(password, bytes.fromhex(saved["salt"])), bytes.fromhex(saved["hash"]))


def lan_ip() -> str:
    """L'adresse de cette machine sur le réseau local. Avec un VPN, la route par défaut donne l'adresse du VPN :
    on demande alors la route vers les box les plus courantes, qui passe par le Wi-Fi ou le câble."""
    # shortcut: seuls les réseaux 192.168.0-1.x, 10.0.0.x et 172.16.0.x sont devinés derrière un VPN ; ailleurs, --bind.
    first = "127.0.0.1"
    for target in ("192.0.2.1", "192.168.1.1", "192.168.0.1", "10.0.0.1", "172.16.0.1"):
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect((target, 9))  # aucune donnée envoyée, sert à connaître l'adresse locale
            ip = probe.getsockname()[0]
            if ipaddress.ip_address(ip).is_private:
                return ip
            first = ip if target == "192.0.2.1" else first
        except OSError:
            pass
        finally:
            probe.close()
    return first  # rien de local trouvé : le refus qui suit explique quoi faire


def doy(md: str) -> int:
    """Rang du jour « MM-JJ » dans une année bissextile (1 à 366) : le 29 février a sa place."""
    return datetime.date(2024, int(md[:2]), int(md[3:])).timetuple().tm_yday


def span(rule: dict) -> int:
    """Durée de la période en jours ; elle peut enjamber le Nouvel An (du 1er décembre au 28 février)."""
    return (doy(rule["end"]) - doy(rule["start"])) % 366 + 1


def covers(rule: dict, day: int) -> bool:
    return (day - doy(rule["start"])) % 366 < span(rule)


def effective(rules: list[dict], day: int) -> int | None:
    """La période qui s'applique ce jour-là : comme sur une table de montage, la piste du dessus (la plus petite) l'emporte."""
    return min((i for i, r in enumerate(rules) if covers(r, day)), key=lambda i: rules[i]["track"], default=None)


def check_rules(rules) -> list[dict]:
    """Programmation : « telle playlist, de telle date à telle date », chaque année."""
    known = {p["id"]: p for p in P.load()["playlists"]}
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise cli.Fail(cli.EXIT_CONFIG, f"Programmation invalide ({MAX_RULES} périodes au plus).")
    out = []
    for n, r in enumerate(rules):
        try:
            ok = isinstance(r, dict) and r.get("playlist") in known and all(MD.match(str(r.get(k, ""))) and doy(r[k]) for k in ("start", "end"))
        except ValueError:  # 30 février
            ok = False
        if not ok:
            raise cli.Fail(cli.EXIT_CONFIG, "Période invalide : il faut une playlist existante, une date de début et une date de fin.")
        # l'ordre et le rythme appartiennent à la période : la même playlist peut passer autrement d'un mois à l'autre
        interval = r.get("interval", known[r["playlist"]].get("interval", 60))
        if interval not in P.INTERVALS:
            raise cli.Fail(cli.EXIT_CONFIG, "Période invalide : ce rythme de changement n'existe pas.")
        track = r.get("track", n)  # la piste : 0 en haut ; plusieurs périodes peuvent s'y suivre, sans se chevaucher
        if type(track) is not int or not 0 <= track < MAX_RULES:
            raise cli.Fail(cli.EXIT_CONFIG, "Période invalide : cette ligne n'existe pas.")
        new = {"playlist": r["playlist"], "start": r["start"], "end": r["end"], "track": track,
               "shuffle": bool(r.get("shuffle", known[r["playlist"]].get("shuffle", True))), "interval": interval}
        if any(o["track"] == track and (covers(o, doy(new["start"])) or covers(new, doy(o["start"]))) for o in out):
            raise cli.Fail(cli.EXIT_CONFIG, "Deux périodes se chevauchent sur la même ligne.")
        out.append(new)
    rank = {t: i for i, t in enumerate(sorted({r["track"] for r in out}))}  # pas de ligne vide entre deux
    return [{**r, "track": rank[r["track"]]} for r in out]


def saved_rules(cfg: dict) -> list[dict]:
    """Les périodes enregistrées dont la playlist existe encore (les règles d'un ancien format sont ignorées)."""
    known = {p["id"]: p for p in P.load()["playlists"]}
    return [{"shuffle": known[r["playlist"]].get("shuffle", True), "interval": known[r["playlist"]].get("interval", 60), "track": n, **r}
            for n, r in enumerate(cfg.get("schedule", [])) if isinstance(r, dict) and "start" in r and r.get("playlist") in known]


class ServerApi(app.Api):
    """L'API de l'app de bureau, plus la programmation. `busy` empêche deux envois simultanés vers la TV."""

    def __init__(self):
        super().__init__()
        self.busy = threading.Lock()
        self.retry_at = 0

    def _exclusive(self, fn, *a):
        if not self.busy.acquire(blocking=False):
            return {"error": "Un envoi vers la télé est déjà en cours. Réessaie dans un instant."}
        try:
            return fn(*a)
        finally:
            self.busy.release()

    def push(self, pid, confirm_delete):
        return self._exclusive(super().push, pid, confirm_delete)

    def pair(self, host=None):
        return self._exclusive(super().pair, host)

    @app.safe
    def about(self):
        return {**super().about(), "updater": False, "server": True}

    @app.safe
    def schedule_get(self):
        """Pour la frise : les périodes, leur place dans l'année, et ce qui passe à l'écran jour par jour."""
        cfg = load_config()
        rules = saved_rules(cfg)
        strip = []  # [premier jour, dernier jour, période ou None], sans trou
        for day in range(1, 367):
            i = effective(rules, day)
            if strip and strip[-1][2] == i:
                strip[-1][1] = day
            else:
                strip.append([day, day, i])
        today = doy(time.strftime("%m-%d"))
        return {"rules": rules, "bars": [[doy(r["start"]), span(r), r["track"]] for r in rules], "strip": strip,
                "day": today, "today": effective(rules, today), "last": cfg.get("last")}

    @app.safe
    def schedule_set(self, rules):
        cfg = load_config()
        cfg["schedule"] = check_rules(rules)
        cli.save_private_json(CONFIG, cfg)
        self.retry_at = 0  # la programmation a changé : on réessaie tout de suite
        return self.schedule_get()

    def tick(self, now: time.struct_time) -> None:
        """Quand la période du jour change, envoie sa playlist. Télé éteinte : nouvel essai toutes les 10 minutes.
        Un envoi fait à la main entre-temps n'est pas défait : on n'envoie qu'aux changements de période."""
        cfg = load_config()
        rules = saved_rules(cfg)
        i = effective(rules, doy(time.strftime("%m-%d", now)))
        key = None if i is None else "|".join(str(rules[i][k]) for k in ("playlist", "start", "end", "shuffle", "interval"))
        if key == cfg.get("applied") or (key and time.mktime(now) < self.retry_at):
            return
        msg = ""
        if key:
            with self.busy:
                try:
                    # jamais de suppression sans accord : si la TV contient des photos que l'app ne gère pas, on s'arrête
                    r = P.push(rules[i]["playlist"], False, shuffle=rules[i]["shuffle"], interval=rules[i]["interval"])
                    if r.get("needs_confirm"):
                        msg = "Des photos que l'app ne gère pas sont sur la télé : envoie une fois la playlist à la main."
                except Exception as e:
                    msg = str(e) or type(e).__name__
            cfg = load_config()
            cfg["last"] = {"at": time.strftime("%Y-%m-%d %H:%M", now), "playlist": rules[i]["playlist"], "error": msg}
            cli.log(f"Programmation : {msg or 'playlist envoyée'}")
        if msg:
            self.retry_at = time.mktime(now) + RETRY
        else:
            cfg["applied"] = key
        cli.save_private_json(CONFIG, cfg)

    def schedule_loop(self) -> None:
        done = None
        while True:
            time.sleep(20)
            now = time.localtime()
            if (stamp := time.strftime("%Y-%m-%d %H:%M", now)) != done:
                done = stamp
                try:
                    self.tick(now)
                except Exception as e:  # la boucle ne doit jamais mourir
                    cli.log(f"Programmation : {type(e).__name__}: {e}")


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, hosts: set[str], secure: bool = False):
        super().__init__(address, Handler)
        self.api, self.hosts, self.secure = ServerApi(), hosts, secure
        self.sessions: dict[str, float] = {}     # empreinte du jeton de session -> expiration
        self.fails: dict[str, list[float]] = {}  # adresse du client -> heures des mots de passe refusés
        self.lock, self.open = threading.Lock(), {}  # adresse du client -> connexions en cours
        self.page = app.UI.read_text(encoding="utf-8").replace("</body>", SHIM + "</body>")
        self.page_csp, self.login_csp = csp(self.page), csp(LOGIN)

    def process_request(self, request, client_address):
        """Refuse d'emblée ce qui ne vient pas du réseau local, et borne les connexions simultanées, au total et
        par appareil : la connexion en trop est fermée au lieu d'ouvrir un fil de plus."""
        ip = client_address[0]
        try:
            local = ipaddress.ip_address(ip).is_private
        except ValueError:
            local = False
        with self.lock:
            if not local or self.open.get(ip, 0) >= MAX_PER_CLIENT or sum(self.open.values()) >= MAX_CLIENTS:
                return self.shutdown_request(request)
            self.open[ip] = self.open.get(ip, 0) + 1
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self.lock:
                self.open[client_address[0]] -= 1
                if not self.open[client_address[0]]:
                    del self.open[client_address[0]]

    def handle_error(self, request, client_address):
        cli.log(f"{client_address[0]} connexion interrompue")  # pas de trace complète pour un client qui raccroche

    def locked_out(self, ip: str) -> bool:
        with self.lock:
            recent = [t for t in self.fails.get(ip, []) if time.time() - t < LOCK_SECONDS]
            self.fails[ip] = recent
            return len(recent) >= MAX_FAILS


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version, protocol_version = "FramePlaylists", "", "HTTP/1.1"
    timeout = 15  # une connexion muette (ou gardée ouverte sans rien demander) est fermée après ce délai

    def setup(self):
        # La poignée de main TLS se fait ici, dans le fil du client et avec un délai : un client qui se
        # connecte sans rien envoyer ne bloque pas l'accueil des autres.
        self.request.settimeout(self.timeout)
        if isinstance(self.request, ssl.SSLSocket):
            self.request.do_handshake()
        super().setup()

    def log_message(self, fmt, *args):
        cli.log(f"{self.client_address[0]} {fmt % args}")

    def reply(self, code: int, body: bytes | dict = b"", ctype: str = "application/json", policy: str = "default-src 'none'", extra=()):
        if isinstance(body, dict):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", policy), *extra):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def refuse(self, code: int, message: str, extra=()):
        self.close_connection = True  # le corps éventuel n'a pas été lu
        self.reply(code, {"error": message}, extra=extra)

    def guard(self) -> bool:
        """Réseau local uniquement, et seulement sous un nom que le serveur connaît (contre le DNS rebinding)."""
        try:
            local = ipaddress.ip_address(self.client_address[0]).is_private
        except ValueError:
            local = False
        if not local or self.headers.get("Host", "").lower() not in self.server.hosts:
            self.refuse(403, "Accès refusé.")
            return False
        return True

    def session(self) -> str | None:
        try:
            token = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))[COOKIE].value
        except (KeyError, http.cookies.CookieError):
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        with self.server.lock:
            if self.server.sessions.get(key, 0) > time.time():
                return key
            self.server.sessions.pop(key, None)
        return None

    def cookie(self, value: str, age: int) -> tuple[str, str]:
        return ("Set-Cookie", f"{COOKIE}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Strict" + ("; Secure" if self.server.secure else ""))

    def do_GET(self):
        if not self.guard():
            return
        if self.path != "/":
            return self.refuse(404, "Introuvable.")
        if self.session():
            self.reply(200, self.server.page.encode(), "text/html; charset=utf-8", self.server.page_csp)
        else:
            self.reply(200, LOGIN.encode(), "text/html; charset=utf-8", self.server.login_csp)

    do_HEAD = do_GET

    def do_POST(self):
        if not self.guard():
            return
        origin, scheme = self.headers.get("Origin"), "https" if self.server.secure else "http"
        if self.headers.get("X-Requested-With") != HEADER or (origin and origin != f"{scheme}://{self.headers['Host']}"):
            return self.refuse(403, "Requête refusée.")
        # Tout est décidé avant de lire le corps : rien d'inconnu ou de non connecté ne fait lire 64 Mo au serveur.
        key, name = self.session(), self.path.removeprefix("/api/")
        if self.path != "/login" and not key:
            return self.refuse(401, "Connexion requise.")
        if self.path not in ("/login", "/logout") and not (self.path.startswith("/api/") and name in ALLOWED):
            return self.refuse(404, "Fonction inconnue.")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.refuse(411, "Taille manquante.")
        if not 0 <= length <= (MAX_BODY if self.path == "/api/import_data" else SMALL_BODY):
            return self.refuse(413, "Envoi trop gros.")
        try:
            data = json.loads(self.rfile.read(length) or b"null")
        except (ValueError, OSError):
            return self.refuse(400, "Requête illisible.")
        if self.path == "/login":
            return self.login(data)
        if self.path == "/logout":
            with self.server.lock:
                self.server.sessions.pop(key, None)
            return self.reply(200, {}, extra=[self.cookie("", 0)])
        if not isinstance(data, list):
            return self.reply(400, {"error": "Arguments invalides."})
        try:
            result = getattr(self.server.api, name)(*data)
        except TypeError:
            return self.reply(400, {"error": "Arguments invalides."})
        self.reply(200, json.dumps(result, ensure_ascii=False).encode())

    def login(self, data):
        ip = self.client_address[0]
        if self.server.locked_out(ip):
            return self.reply(429, {"error": "Trop d'essais. Réessaie dans un quart d'heure."}, extra=[("Retry-After", str(LOCK_SECONDS))])
        if not check_password(data.get("password") if isinstance(data, dict) else None):
            with self.server.lock:
                self.server.fails.setdefault(ip, []).append(time.time())
            return self.reply(403, {"error": "Mot de passe incorrect."})
        token = secrets.token_urlsafe(32)
        with self.server.lock:
            now = time.time()
            self.server.sessions = {k: v for k, v in self.server.sessions.items() if v > now}
            self.server.sessions[hashlib.sha256(token.encode()).hexdigest()] = now + SESSION_SECONDS
            self.server.fails.pop(ip, None)
        self.reply(200, {}, extra=[self.cookie(token, SESSION_SECONDS)])


def make_server(bind: str, port: int, allow_hosts=(), cert=None, key=None) -> Server:
    try:
        ip = ipaddress.ip_address(bind)
    except ValueError:
        raise cli.Fail(cli.EXIT_CONFIG, f"--bind attend une adresse IP, pas {bind!r}.")
    if not ip.is_private or ip.is_unspecified:
        raise cli.Fail(cli.EXIT_CONFIG, f"{bind} n'est pas une adresse du réseau local : le serveur refuse d'écouter ailleurs. "
                       "Si un VPN est actif, donne l'adresse Wi-Fi de cette machine avec --bind.")
    names = {bind, socket.gethostname().lower(), socket.gethostname().lower().split(".")[0] + ".local", *[h.lower() for h in allow_hosts]}
    if ip.is_loopback:
        names.add("localhost")
    try:
        server = Server((bind, port), set(), secure=bool(cert))
    except OSError as e:
        raise cli.Fail(cli.EXIT_CONFIG, f"Impossible d'écouter sur {bind}:{port} ({e.strerror or e}). Si le port est déjà "
                       "utilisé par un autre programme, choisis-en un autre avec --port.")
    port = server.server_address[1]
    server.hosts = {f"{n}:{port}" for n in names} | ({*names} if port == (443 if cert else 80) else set())
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)  # voir Handler.setup
    return server


def serve(args) -> int:
    bind = args.bind or lan_ip()
    server = make_server(bind, args.port, args.allow_host or (), args.cert, args.key)
    # après l'ouverture du port : un lancement qui échoue ne change pas le mot de passe
    if args.reset_password or not load_config().get("password"):
        cli.log(f"\nMot de passe (affiché cette seule fois, note-le) : {set_password()}\n"
                "Pour en générer un nouveau : frame-art serve --reset-password\n")
    threading.Thread(target=server.api.schedule_loop, daemon=True).start()
    scheme = "https" if args.cert else "http"
    cli.log(f"Frame Playlists sur {scheme}://{bind}:{server.server_address[1]} (réseau local uniquement). Ctrl+C pour arrêter.")
    if not args.cert:
        cli.log("Attention : sans --cert/--key le trafic n'est pas chiffré. À réserver à ton réseau domestique.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
