import os
import tempfile
import unittest

# avant tout import de frame_art : sinon les tests écrivent dans la vraie bibliothèque de l'utilisateur
os.environ.setdefault("FRAME_PLAYLISTS_HOME", tempfile.mkdtemp())
os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())  # jeton et suivi de la TV : jamais les vrais
os.environ["FRAME_PLAYLISTS_CACHE"] = tempfile.mkdtemp()
from frame_art import cli, museum  # noqa: E402


class MuseumTest(unittest.TestCase):
    def test_memory_does_not_grow_forever(self):
        memo = {}
        for n in range(museum.MAX_MEMO * 3):
            museum.remember(memo, n, n)
        self.assertLessEqual(len(memo), museum.MAX_MEMO)
        for n in range(museum.MAX_IMAGES + 10):
            museum.work(f"t-{n}", "", "", "", museum.AIC, [], {})
        self.assertLessEqual(len(museum._images), museum.MAX_IMAGES)
        self.assertIn(f"t-{museum.MAX_IMAGES + 9}", museum._images)  # les plus récents restent

    def test_fits_only_large_landscape_works(self):
        self.assertTrue(museum.fits(3000, 2000))
        self.assertTrue(museum.fits("3400", "2603"))   # Cleveland renvoie des chaînes
        self.assertFalse(museum.fits(2000, 3000))      # portrait
        self.assertFalse(museum.fits(1200, 800))       # trop petit pour la 4K
        self.assertFalse(museum.fits(9000, 900))       # rouleau panoramique
        self.assertFalse(museum.fits(None, None))

    def test_caption(self):
        self.assertEqual(museum.caption("Water Lilies", "Claude Monet", "1906", museum.AIC),
                         "Water Lilies · Claude Monet, 1906 · Art Institute of Chicago")
        self.assertEqual(museum.caption("Sans auteur", "", None, museum.CMA), "Sans auteur · Cleveland Museum of Art")

    def test_rejects_unknown_ids(self):
        with self.assertRaises(cli.Fail):
            museum.fetch("https://exemple.test/x.jpg", "full")

    def test_every_category_has_a_cover(self):
        f = museum.facets()
        for card in f["styles"] + f["periods"] + f["subjects"]:
            self.assertTrue(card["cover"], card["name"])
            self.assertIn(card["cover"], museum._images)

    def test_search_merges_museums_and_survives_one_failure(self):
        real = museum.aic_search, museum.cma_search, museum.nga_search
        museum.nga_search = lambda *a: ([], False)
        one = lambda i: museum.work(i, i, "", "", museum.AIC, [], {})
        def broken(*a):
            raise museum.requests.ConnectionError("coupé")
        try:
            museum.aic_search = lambda *a: ([one("a1"), one("a2"), one("a3")], True)
            museum.cma_search = lambda *a: ([one("c1")], False)
            r = museum.search(q="t1", style="inconnu")
            self.assertEqual([w["id"] for w in r["works"]], ["a1", "c1", "a2", "a3"])  # entrelacés
            self.assertTrue(r["more"])
            museum.cma_search = broken
            self.assertEqual(len(museum.search(q="t2")["works"]), 3)
            museum.aic_search = broken
            with self.assertRaises(cli.Fail):
                museum.search(q="t3")
        finally:
            museum.aic_search, museum.cma_search, museum.nga_search = real

    def test_images_are_only_fetched_from_museum_hosts(self):
        for url in ("http://openaccess-cdn.clevelandart.org/a.jpg", "https://api.nga.gov.evil.example/a.jpg", "file:///etc/passwd", "http://127.0.0.1/"):
            museum._images["x"] = {"small": url}
            with self.assertRaises(cli.Fail):
                museum.fetch("x", "small")

    def test_api_keys_are_private_and_never_returned(self):
        museum.SERVICES["demo"] = {"name": "Démo", "url": "https://example.org", "note": ""}
        try:
            for bad in ("court", "avec espace dedans", "x" * 201, "clé-accentuée-é"):
                with self.assertRaises(cli.Fail, msg=bad):
                    museum.set_key("demo", bad)
            with self.assertRaises(cli.Fail):
                museum.set_key("inconnu", "abcdefgh1234")
            museum.set_key("demo", "  abcdefgh1234  ")
            self.assertEqual(museum.api_key("demo"), "abcdefgh1234")
            self.assertEqual(museum.KEYS.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("abcdefgh1234", str(museum.services()))
            self.assertEqual({x["state"] for x in museum.services()}, {"included", "add", "set", "soon"})
            demo = lambda: next(x for x in museum.services() if x["id"] == "demo")
            self.assertTrue(demo()["set"])
            museum.set_key("demo", "")
            self.assertFalse(demo()["set"])
        finally:
            del museum.SERVICES["demo"]

    def test_chicago_images_use_only_the_sizes_the_museum_allows(self):
        allowed = {"400", "843", "1200", "1686"}
        for width in (1600, 1686, 3000, 9000):
            for url in museum.aic_images("x", width).values():
                self.assertIn(url.split("/full/")[1].split(",")[0], allowed)
        self.assertIn("/1686,/", museum.aic_images("x", 5000)["full"])

    def test_europeana_needs_the_users_key_and_keeps_it_out_of_the_cache(self):
        calls, real = [], museum.requests
        item = {"id": "/1/A", "title": ["Gezicht op Delft"], "dcTitleLangAware": {"nl": ["Gezicht op Delft"], "en": ["View of Delft"]},
                "dcCreatorLangAware": {"def": ["http://viaf.org/1", "Johannes\u00a0Vermeer"]}, "year": ["1660"], "dataProvider": ["Mauritshuis"],
                "edmIsShownBy": ["https://images.example.org/delft.jpg"], "edmPreview": ["https://api.europeana.eu/thumbnail/v2/url.json?uri=x&type=IMAGE"]}
        unsafe = {**item, "id": "/1/B", "edmIsShownBy": ["http://images.example.org/b.jpg"]}  # pas en https : écarté
        class Fake:
            RequestException = real.RequestException
            @staticmethod
            def get(url, params, headers, **kw):
                assert url.startswith("https://api.europeana.eu/") and kw["allow_redirects"] is False  # la clé ne suit aucune redirection
                calls.append((params, headers))
                return type("R", (), {"raise_for_status": lambda self: None, "status_code": 200,
                                      "json": lambda self: {"success": True, "totalResults": 2, "items": [item, unsafe]}})()
        museum.requests = Fake
        try:
            self.assertNotIn(museum.EUR, museum.sources())
            self.assertEqual(museum.eur_search("", [], [], [], 1), ([], False))  # sans clé : aucun appel
            museum.set_key("europeana", "clé-secrète-123".encode("ascii", "ignore").decode())
            self.assertIn(museum.EUR, museum.facets()["sources"])
            works, more = museum.eur_search("vermeer", [], ["XVIIe siècle"], ["Hiver"], 1)
            params, headers = calls[-1]  # calls[0] est la vérification de la clé à l'enregistrement
            self.assertEqual(headers["X-Api-Key"], museum.api_key("europeana"))
            self.assertIn('"vermeer"', params["query"])
            self.assertIn("winterlandschap", params["query"])
            self.assertIn("YEAR:([1600 TO 1699])", params["qf"])
            self.assertTrue(any("publicdomain" in f for f in params["qf"]))
            self.assertEqual([(w["title"], w["artist"], w["source"]) for w in works], [("View of Delft", "Johannes Vermeer", museum.EUR)])
            self.assertIn("Mauritshuis (via Europeana)", works[0]["caption"])
            self.assertEqual(museum.eur_search("", ["Baroque"], [], [], 1), ([], False))  # pas de style chez Europeana
            secret = museum.api_key("europeana")
            for f in (museum.CACHE / "api").glob("*.json"):
                self.assertNotIn(secret, f.read_text(encoding="utf-8") + f.name)
        finally:
            museum.requests = real
            museum.set_key("europeana", "")

    def test_every_museum_card_has_a_credited_photo(self):
        shots = {p["name"]: p for p in museum.photos()}
        self.assertEqual(set(shots), {s["name"] for s in museum.services()})
        for p in shots.values():
            self.assertTrue(p["author"] and p["licence"].startswith("CC ") and p["url"].startswith("https://commons.wikimedia.org/wiki/File:"), p["name"])
            self.assertTrue(p["src"].startswith("data:image/jpeg;base64,/9j/"))  # un vrai JPEG, livré avec l'app

    def test_a_refused_key_is_not_saved(self):
        real, status = museum.requests, [401]
        class Fake:
            RequestException = real.RequestException
            @staticmethod
            def get(url, params, headers, **kw):
                assert kw["allow_redirects"] is False
                return type("R", (), {"status_code": status[0]})()
        museum.requests = Fake
        try:
            for code in (401, 500):  # refusée, ou service en panne : dans le doute rien n'est enregistré
                status[0] = code
                with self.assertRaises(cli.Fail):
                    museum.set_key("europeana", "abcdefgh1234")
                self.assertEqual(museum.api_key("europeana"), "")
            status[0] = 200
            museum.set_key("europeana", "abcdefgh1234")
            self.assertEqual(museum.api_key("europeana"), "abcdefgh1234")
        finally:
            museum.requests = real
            museum.set_key("europeana", "")

    def test_partner_images_are_never_fetched_from_private_addresses(self):
        for url in ("http://example.org/a.jpg", "https://127.0.0.1/a.jpg", "https://192.168.1.1/a.jpg", "https://10.0.0.5/a.jpg",
                    "https://localhost/a.jpg", "https://[::1]/a.jpg", "https://169.254.169.254/latest", "file:///etc/passwd", "https:///x"):
            self.assertFalse(museum.public_host(url), url)
            museum._images["eur-x"] = {"full": url}
            with self.assertRaises(cli.Fail, msg=url):
                museum.fetch("eur-x", "full")

    def test_washington_is_searched_in_the_embedded_index(self):
        works, more = museum.nga_search("", ["Impressionnisme"], ["XIXe siècle"], ["Paysages"], 1)
        self.assertTrue(works and all(w["source"] == museum.NGA and "Impressionnisme" in w["tags"] for w in works))
        self.assertIn("/full/3840,/", museum._images[works[0]["id"]]["full"])
        self.assertLess(len(works), len(museum.nga_search("", ["Impressionnisme", "Réalisme"], [], [], 1)[0]))
        self.assertTrue(museum.nga_search("constable", [], [], [], 1)[0])
        self.assertEqual(museum.nga_search("zzzz", [], [], [], 1), ([], False))
        self.assertTrue(museum.nga_search("", [], [], [], 1)[1])  # d'autres pages

    def test_multiple_choices_cost_few_requests_and_are_cached(self):
        calls, real = [], museum.requests
        class Fake:
            RequestException, ConnectionError = real.RequestException, real.ConnectionError
            @staticmethod
            def post(url, json, **kw):
                calls.append(("aic", json))
                return Fake.answer({"data": [], "pagination": {"total_pages": 1}})
            @staticmethod
            def get(url, params, **kw):
                calls.append(("cma", params.get("q")))
                return Fake.answer({"data": [], "info": {"total": 0}})
            @staticmethod
            def answer(body):
                return type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: body})()
        museum.requests = Fake
        try:
            museum.search(style=["Réalisme", "Impressionnisme"], subject=["Fleurs"])
            self.assertEqual([c[0] for c in calls].count("aic"), 1)  # Chicago : un seul appel, avec un « OU »
            self.assertEqual(sorted(c[1] for c in calls if c[0] == "cma"), ["impressionism flowers", "realism flowers"])
            museum.search(style=["Impressionnisme", "Réalisme"], subject="Fleurs")  # même sélection, autre ordre
            self.assertEqual(len(calls), 3)
            museum._found.clear(); museum._api.clear()  # comme après un redémarrage : le cache disque répond
            museum.search(style=["Réalisme", "Impressionnisme"], subject=["Fleurs"])
            self.assertEqual(len(calls), 3)
            museum.search(style=["Réalisme", "Impressionnisme", "Baroque"], subject=["Fleurs"])
            self.assertEqual([c[1] for c in calls[3:] if c[0] == "cma"], ["baroque flowers"])  # seule la nouvelle combinaison part
            # 3 styles × 3 sujets = 9 combinaisons : 6 sur la première page, les 3 autres sur la suivante, aucune oubliée
            del calls[:]
            many = dict(style=["Rococo", "Baroque", "Renaissance"], subject=["Hiver", "Ciels", "Montagnes"])
            self.assertTrue(museum.search(**many)["more"])
            museum.search(**many, page=2)
            asked = [c[1] for c in calls if c[0] == "cma"]
            self.assertEqual((len(asked), len(set(asked))), (9, 9))
        finally:
            museum.requests = real

if __name__ == "__main__":
    unittest.main()
