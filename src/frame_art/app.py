"""Frame Playlists : fenêtre native (pywebview) au-dessus du moteur de playlists."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import webbrowser
from pathlib import Path

from frame_art import __version__, cli, museum, playlists as P, updater

UI = Path(__file__).parent / "ui" / "index.html"
MAX_DROP = 200 * 1024 * 1024  # garde-fou : un fichier déposé au-delà est refusé
IMAGE_TYPES = ("Images (*.jpg;*.jpeg;*.png;*.heic;*.heif;*.webp;*.tif;*.tiff;*.bmp;*.gif)",)


SETTINGS = cli.STATE_DIR / "settings.json"  # préférences de l'interface (langue, présentation déjà vue)


SEEN = ("welcomed", "museum_hint")  # déjà vus, à ne plus montrer : présentation, bandeau d'Explorer


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def safe(fn):
    """Toute erreur revient au JS sous forme {"error": ...} au lieu d'une promesse rejetée muette."""
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except cli.Fail as e:
            return {"error": str(e)}
        except Exception as e:
            return {"error": f"{type(e).__name__} : {e}"}
    wrapper.__name__ = fn.__name__
    return wrapper


class Api:
    def __init__(self):
        self.window = None
        self.progress = {}
        self.picked = []

    @safe
    def state(self):
        db = P.load()
        def cover(p):  # la première photo, pour les cartes : sans ça l'interface chargeait toute la playlist
            try:
                return P.thumb(p["photos"][0])
            except (IndexError, OSError, ValueError):
                return ""
        return {"playlists": [{"id": p["id"], "name": p["name"], "count": len(p["photos"]), "cover": cover(p),
                               "shuffle": p.get("shuffle", True), "interval": p.get("interval", 60)} for p in db["playlists"]],
                "active": db.get("active"), "pushed_at": db.get("pushed_at"), "intervals": P.INTERVALS}

    @safe
    def playlist(self, pid):
        db = P.load()
        p, captions = P.get(db, pid), db.get("captions", {})
        return {**p, "thumbs": [{"sha": s, "src": P.thumb(s), "caption": captions.get(s, "")} for s in p["photos"]]}

    @safe
    def create(self, name):
        return P.create(name)

    @safe
    def update(self, pid, fields):
        return P.update(pid, **fields)

    @safe
    def delete(self, pid):
        P.delete(pid)
        return {}

    @safe
    def pick_photos(self):
        """Ouvre le sélecteur de fichiers. Les chemins restent côté Python : le JS ne reçoit que les noms
        et importe ensuite photo par photo avec import_picked, pour afficher la progression."""
        import webview  # seulement dans l'app de bureau : le mode serveur n'a pas de fenêtre
        paths = self.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=IMAGE_TYPES)
        self.picked = list(paths or [])
        return {"names": [Path(p).name for p in self.picked]}

    @safe
    def import_picked(self, i):
        path = self.picked[int(i)]
        try:
            return self._imported(P.import_photo(path))
        except Exception as e:
            return {"error": P.import_error(Path(path).name, e)}

    @safe
    def import_data(self, name, b64):
        """Photo glissée-déposée (Photos, Finder…) : convertie dans la bibliothèque, sans toucher aux playlists.
        Le JS en importe plusieurs en parallèle puis les ajoute dans l'ordre avec append_photos."""
        if len(b64) > MAX_DROP * 4 // 3:
            return {"error": f"{name} : fichier trop gros"}
        suffix = Path(str(name)).suffix.lower()[:6] or ".jpg"
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d) / f"drop{suffix}"
            tmp.write_bytes(base64.b64decode(b64))
            try:
                return self._imported(P.import_photo(str(tmp)))
            except Exception as e:
                return {"error": P.import_error(str(name), e)}

    @staticmethod
    def _imported(sha):
        return {"sha": sha, "src": P.thumb(sha)}

    @safe
    def append_photos(self, pid, shas):
        P.append_photos(pid, shas)
        return {}

    @safe
    def remove_photo(self, pid, sha):
        P.remove_photo(pid, sha)
        return {}

    @safe
    def museum_facets(self):
        museum.trim_cache()
        return museum.facets()

    @safe
    def museum_search(self, query):
        return museum.search(**{k: query.get(k) or [] for k in ("style", "period", "subject", "source")},
                             q=query.get("q") or "", page=query.get("page") or 1)

    @safe
    def museum_preview(self, wid, big=False):
        return {"src": museum.preview(wid, bool(big))}

    @safe
    def import_work(self, wid, caption):
        try:
            return self._imported(museum.import_work(wid, caption))
        except Exception as e:
            return {"error": f"téléchargement impossible ({type(e).__name__})"}

    @safe
    def tv_status(self):
        return P.tv_status()

    def get_progress(self):
        return self.progress

    @safe
    def push(self, pid, confirm_delete):
        self.progress = {"step": "connect"}
        try:
            return P.push(pid, confirm_delete, progress=lambda **kw: setattr(self, "progress", kw))
        finally:
            self.progress = {}

    @safe
    def tv_frames(self):
        return P.tv_frames()

    @safe
    def tv_use(self, host):
        return P.tv_use(host)

    @safe
    def tv_forget(self):
        return P.tv_forget()

    @safe
    def pair(self, host=None):
        self.progress = {"step": "find"}
        try:
            return P.pair(progress=lambda **kw: setattr(self, "progress", kw), host=host)
        finally:
            self.progress = {}

    @safe
    def services(self):
        return museum.services()

    @safe
    def set_key(self, service, value):
        museum.set_key(service, value)
        return {}

    @safe
    def museum_photos(self):
        return museum.photos()

    @safe
    def open_photo_page(self, name):
        webbrowser.open(museum.PHOTOS[name][4])  # l'adresse vient de l'app, jamais de l'interface
        return {}

    @safe
    def open_key_page(self, service):
        webbrowser.open(museum.SERVICES[service]["url"])  # l'adresse vient de l'app, jamais de l'interface
        return {}

    @safe
    def about(self):
        prefs = load_settings()
        return {"version": __version__, "updater": updater.available(), "lang": prefs.get("lang", ""),
                **{k: bool(prefs.get(k)) for k in SEEN}}

    @safe
    def seen(self, what):
        if what not in SEEN:
            raise cli.Fail(cli.EXIT_CONFIG, "Réglage inconnu.")
        cli.save_private_json(SETTINGS, {**load_settings(), what: True})
        return {}

    @safe
    def set_lang(self, lang):
        if lang not in ("fr", "en"):
            raise cli.Fail(cli.EXIT_CONFIG, "Langue inconnue.")
        cli.save_private_json(SETTINGS, {**load_settings(), "lang": lang})
        return {}

    @safe
    def check_updates(self):
        updater.check()
        return {}


def main():
    import webview
    api = Api()
    api.window = webview.create_window("Frame Playlists", url=str(UI), js_api=api, width=1120, height=760,
                                       min_size=(820, 560), background_color="#f3f1f6")
    # Fenêtre fermée : on quitte tout de suite. Sinon Python attend la fin des appels en cours, et la recherche
    # de la télé (relancée toutes les 30 s) peut durer 30 s quand elle est éteinte. Les écritures sont atomiques.
    api.window.events.closed += lambda: os._exit(0)
    webview.start(updater.start)


if __name__ == "__main__":
    main()
