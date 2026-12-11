"""Index des tableaux de la National Gallery of Art (Washington) embarqué dans l'app.

Le musée n'a pas d'API de recherche : il publie ses données en gros fichiers CSV (200 Mo), ré-exportés chaque
jour. Ce script les réduit aux peintures libres de droits, en paysage et assez grandes, dans un petit fichier
JSON que l'app interroge sur place.

    uv run python macos/nga_index.py            reconstruit l'index seulement si les données du musée ont changé
    uv run python macos/nga_index.py --from DIR utilise des CSV déjà téléchargés dans DIR

Lancé par macos/release.sh avant chaque publication. Deux garde-fous évitent le travail inutile : si les trois
fichiers du musée ont la même empreinte qu'à la dernière construction, rien n'est téléchargé ; et si, après
reconstruction, la liste des tableaux est identique, le fichier n'est pas réécrit.
"""
import csv
import json
import sys
import tempfile
from pathlib import Path

import requests

REPO = "NationalGalleryOfArt/opendata"
FILES = ("objects.csv", "published_images.csv", "objects_terms.csv")
OUT = Path(__file__).resolve().parent.parent / "src/frame_art/data/nga.json"
SEEN = Path(__file__).resolve().parent / "releases/nga_files.json"  # hors dépôt : empreintes déjà traitées sur cette machine
HEADERS = {"User-Agent": "FramePlaylists (https://github.com/Tibserre/FramePlaylists)"}
MIN_W, MIN_RATIO, MAX_RATIO = 1600, 1.2, 2.4  # mêmes règles que frame_art.museum.fits
FIELDS = ["uuid", "title", "artist", "date", "year", "width", "style", "terms"]


def upstream() -> dict:
    """Empreinte (SHA git) de chaque fichier de données chez le musée : un appel léger, sans rien télécharger."""
    r = requests.get(f"https://api.github.com/repos/{REPO}/contents/data", headers=HEADERS, timeout=30)
    r.raise_for_status()
    return {f["name"]: f["sha"] for f in r.json() if f["name"] in FILES}


def download(folder: Path) -> None:
    for name in FILES:
        print(f"  téléchargement de {name}…", flush=True)
        with requests.get(f"https://raw.githubusercontent.com/{REPO}/main/data/{name}", headers=HEADERS, timeout=600, stream=True) as r:
            r.raise_for_status()
            with open(folder / name, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)


def rows(path: Path):
    csv.field_size_limit(10 ** 9)
    with open(path, encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f)


def build(folder: Path) -> list[list]:
    paintings = {r["objectid"]: r for r in rows(folder / "objects.csv") if r["classification"] == "Painting"}
    images = {}
    for r in rows(folder / "published_images.csv"):
        oid = r["depictstmsobjectid"]
        if oid in paintings and oid not in images and r["viewtype"] == "primary" and r["openaccess"] == "1":
            w, h = int(r["width"] or 0), int(r["height"] or 0)
            if w >= MIN_W and h and MIN_RATIO <= w / h <= MAX_RATIO:
                images[oid] = (r["uuid"], w)
    style, terms = {}, {oid: [] for oid in images}
    for r in rows(folder / "objects_terms.csv"):
        if r["objectid"] in images:
            if r["termtype"] == "Style":
                style.setdefault(r["objectid"], r["term"])
            elif r["termtype"] in ("Keyword", "Theme") and r["term"] not in terms[r["objectid"]]:
                terms[r["objectid"]].append(r["term"])
    out = []
    # d'abord les tableaux dont le style est renseigné (le cœur de la collection), puis par ordre d'entrée au musée
    for oid in sorted(images, key=lambda o: (o not in style, int(o))):
        p, (uuid, width) = paintings[oid], images[oid]
        year = int(p["beginyear"]) if p["beginyear"].lstrip("-").isdigit() else None
        out.append([uuid, p["title"], p["attribution"], p["displaydate"], year, width, style.get(oid, ""), terms[oid]])
    return out


def main() -> None:
    local = Path(sys.argv[2]) if sys.argv[1:2] == ["--from"] else None
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    shas = {} if local else upstream()
    seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else old.get("files")
    if not local and seen == shas:
        print(f"Index NGA à jour ({len(old['works'])} tableaux) : les données du musée n'ont pas changé.")
        return
    with tempfile.TemporaryDirectory() as tmp:
        folder = local or Path(tmp)
        if not local:
            download(folder)
        works = build(folder)
    if len(works) < 500:  # garde-fou : un export tronqué ou un format changé ne doit pas vider l'index
        sys.exit(f"Index NGA : seulement {len(works)} tableaux trouvés, format des données changé ? Index conservé.")
    if shas:  # même si la liste des tableaux n'a pas bougé : sinon ces 200 Mo seraient retéléchargés à chaque publication
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(json.dumps(shas), encoding="utf-8")
    if works == old.get("works"):
        print(f"Index NGA inchangé ({len(works)} tableaux) : les fichiers du musée ont bougé, pas ses tableaux.")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"files": shas or old.get("files", {}), "fields": FIELDS, "works": works},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Index NGA reconstruit : {len(works)} tableaux ({len(old.get('works', []))} avant), {OUT.stat().st_size // 1024} Ko.")


if __name__ == "__main__":
    main()
