import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

os.environ.setdefault("FRAME_PLAYLISTS_HOME", tempfile.mkdtemp())
os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())  # jeton et suivi de la TV : jamais les vrais  # avant tout import de frame_art
from frame_art import playlists as P  # noqa: E402

assert "Application Support" not in str(P.LIB), "les tests ne doivent jamais toucher la vraie bibliothèque"


def age_library():
    """Vieillit la bibliothèque au-delà du délai de grâce du nettoyage (10 min)."""
    for f in list(P.PHOTOS.glob("*.jpg")) + list(P.THUMBS.glob("*.jpg")):
        os.utime(f, (0, 0))


def img(color, fmt="JPEG"):
    p = Path(tempfile.mkdtemp()) / f"x.{fmt.lower()}"
    Image.new("RGB", (640, 360), color).save(p, fmt)
    return str(p)


class PlaylistTest(unittest.TestCase):
    def test_unreadable_file_is_never_read_as_an_empty_library(self):
        pl = P.create("à garder")
        self.addCleanup(P.delete, pl["id"])
        good = P.DB.read_bytes()
        try:
            P.DB.write_text("{ abîmé", encoding="utf-8")
            with self.assertRaisesRegex(P.cli.Fail, "illisible"):
                P.create("autre")  # sinon : bibliothèque réécrite vide, puis photos effacées au nettoyage
            self.assertEqual(P.DB.read_text(encoding="utf-8"), "{ abîmé")
        finally:
            P.DB.write_bytes(good)
        self.assertIn(pl["id"], [p["id"] for p in P.load()["playlists"]])

    def test_cards_get_their_cover_without_loading_the_playlist(self):
        from frame_art import app
        pl, empty = P.add_photos(P.create("couverture")["id"], [img((7, 7, 70))])[0], P.create("vide")
        self.addCleanup(P.delete, pl["id"])
        self.addCleanup(P.delete, empty["id"])
        covers = {p["id"]: p["cover"] for p in app.Api().state()["playlists"]}
        self.assertEqual((covers[pl["id"]], covers[empty["id"]]), (P.thumb(pl["photos"][0]), ""))

    def test_dedupe_and_gc(self):
        pl = P.create("t")
        a, b = img((1, 2, 3)), img((9, 9, 9), "PNG")
        pl, err = P.add_photos(pl["id"], [a, a, b, __file__])
        self.assertEqual(len(pl["photos"]), 2)
        self.assertEqual(len(err), 1)  # le .py n'est pas une image
        sha = pl["photos"][0]
        age_library()
        P.remove_photo(pl["id"], sha)
        self.assertFalse((P.PHOTOS / f"{sha}.jpg").exists())  # plus utilisée : nettoyée
        P.delete(pl["id"])
        self.assertEqual(list(P.PHOTOS.glob("*.jpg")), [])

    def test_shared_photo_kept(self):
        a = img((5, 5, 5))
        p1, p2 = P.create("a"), P.create("b")
        sha = P.add_photos(p1["id"], [a])[0]["photos"][0]
        P.add_photos(p2["id"], [a])
        P.delete(p1["id"])
        self.assertTrue((P.PHOTOS / f"{sha}.jpg").exists())

    def test_fresh_import_survives_gc(self):
        sha = P.import_photo(img((7, 7, 7)))  # importée, pas encore ajoutée à une playlist
        P.delete(P.create("e")["id"])  # déclenche le nettoyage
        self.assertTrue((P.PHOTOS / f"{sha}.jpg").exists())

    def test_interval_validated(self):
        with self.assertRaises(ValueError):
            P.update(P.create("c")["id"], interval=7)


    def test_untrusted_ids_rejected(self):
        pid = P.create("d")["id"]
        for bad in ("../../etc/passwd", "x" * 64, "0" * 63):
            with self.assertRaises(ValueError):
                P.remove_photo(pid, bad)
        with self.assertRaises(ValueError):
            P.update(pid, photos=["../secret"])
        with self.assertRaises(ValueError):
            P.update(pid, photos=["a" * 64])  # bien formé mais absent de la bibliothèque


class FakeArt:
    """TV simulée : ignore le mode aléatoire au premier réglage (comportement observé)."""
    def __init__(self, current, flaky=1):
        self.current, self.flaky, self.selected, self.sets = current, flaky, [], 0
        self.state = {"value": "off", "type": ""}

    def get_current(self):
        return {"content_id": self.current}

    def select_image(self, cid, show=True):
        self.selected.append(cid)
        self.state = {"value": "off", "type": ""}

    def set_slideshow_status(self, duration, shuffle, category_id=None):
        self.sets += 1
        t = "shuffleslideshow" if shuffle and self.sets > self.flaky else "slideshow"
        self.state = {"value": str(duration), "type": t}

    def get_slideshow_status(self):
        return self.state


class SlideshowTest(unittest.TestCase):
    def setUp(self):
        P.time.sleep = lambda s: None  # pas d'attente en test

    def test_no_select_when_current_in_playlist_and_retry(self):
        art = FakeArt("B", flaky=1)
        s = P.start_slideshow(art, ["A", "B"], 1440, True)
        self.assertEqual(art.selected, [])
        self.assertEqual((s["type"], s["value"]), ("shuffleslideshow", "1440"))
        self.assertEqual(art.sets, 2)

    def test_select_when_current_outside_playlist(self):
        art = FakeArt("Z", flaky=0)
        s = P.start_slideshow(art, ["A", "B"], 60, False)
        self.assertEqual(art.selected, ["A"])
        self.assertEqual((s["type"], s["value"]), ("slideshow", "60"))

    def test_gives_up_after_three(self):
        art = FakeArt("A", flaky=99)
        s = P.start_slideshow(art, ["A"], 15, True)
        self.assertEqual(art.sets, 3)
        self.assertEqual(s["type"], "slideshow")  # l'app affichera l'avertissement


if __name__ == "__main__":
    unittest.main()


class FakeTV(FakeArt):
    """TV complète simulée : « Mes photos » = self.photos."""
    def __init__(self, photos):
        super().__init__(photos[0] if photos else None, flaky=0)
        self.photos, self.n = list(photos), 0

    def available(self, category):
        return [{"content_id": c} for c in self.photos]

    def upload(self, data, **kw):
        self.n += 1
        self.photos.append(f"MY_F{self.n}")
        return f"MY_F{self.n}"

    def delete_list(self, cids):
        self.photos = [c for c in self.photos if c not in cids]


class PushTest(unittest.TestCase):
    def setUp(self):
        P.time.sleep = lambda s: None
        self.manifest = {"images": {}}
        self.tv = FakeTV(["PERSO1"])
        self.saved = (P.cli.connect, P.cli.resolve_host, P.cli.load_manifest, P.cli.save_manifest)
        P.cli.connect, P.cli.resolve_host = lambda host: self.tv, lambda args: "tv"
        P.cli.load_manifest, P.cli.save_manifest = lambda: self.manifest, lambda m: None

    def tearDown(self):
        P.cli.connect, P.cli.resolve_host, P.cli.load_manifest, P.cli.save_manifest = self.saved

    def test_push_steps_and_idempotence(self):
        pl = P.add_photos(P.create("p")["id"], [img((10, 0, 0)), img((0, 10, 0))])[0]
        self.assertEqual(P.push(pl["id"], False), {"needs_confirm": ["PERSO1"]})
        self.assertEqual(self.tv.photos, ["PERSO1"])  # rien touché sans accord
        seen = []
        r = P.push(pl["id"], True, progress=lambda **kw: seen.append(kw))
        self.assertEqual((r["uploads"], r["removed"], r["count"], r["mismatch"]), (2, 1, 2, False))
        self.assertEqual(self.tv.photos, ["MY_F1", "MY_F2"])
        self.assertEqual([k["step"] for k in seen],
                         ["connect", "scan", "upload", "upload", "upload", "clean", "slideshow"])
        self.assertEqual(seen[3], {"step": "upload", "done": 1, "total": 2, "sha": pl["photos"][1]})
        r = P.push(pl["id"], False)  # second envoi : rien à faire
        self.assertEqual((r["uploads"], r["removed"]), (0, 0))

    def test_changes_made_during_a_push_are_kept(self):
        pl = P.add_photos(P.create("avant")["id"], [img((30, 0, 0))])[0]
        self.addCleanup(lambda: [P.delete(i) for i in (pl["id"], self.other)])
        upload = self.tv.upload

        def slow(data, **kw):  # l'envoi dure des minutes : pendant ce temps, on renomme et on crée
            P.update(pl["id"], name="renommée")
            self.other = P.create("créée pendant l'envoi")["id"]
            return upload(data, **kw)
        self.tv.upload = slow
        P.push(pl["id"], True)
        db = P.load()
        self.assertEqual(P.get(db, pl["id"])["name"], "renommée")
        self.assertTrue(P.get(db, self.other))
        self.assertEqual(db["active"], pl["id"])

    def test_photos_from_the_old_period_mode_are_not_removed_without_consent(self):
        pl = P.add_photos(P.create("o")["id"], [img((0, 0, 40))])[0]
        self.addCleanup(P.delete, pl["id"])
        self.tv.photos = ["SYNC1"]
        self.manifest["images"]["f" * 64] = {"content_id": "SYNC1", "file": "/photos/noel.jpg"}
        self.assertEqual(P.push(pl["id"], False), {"needs_confirm": ["SYNC1"]})
        self.assertEqual(self.tv.photos, ["SYNC1"])

    def test_a_retried_upload_leaves_no_copy_on_the_tv(self):
        pl = P.add_photos(P.create("r")["id"], [img((0, 50, 50))])[0]
        self.addCleanup(P.delete, pl["id"])
        self.tv.photos = []
        upload, calls = self.tv.upload, []

        def lost_answer(data, **kw):  # la TV garde la photo, mais sa première réponse se perd
            cid = upload(data, **kw)
            calls.append(cid)
            if len(calls) == 1:
                raise OSError("timeout")
            return cid
        self.tv.upload = lost_answer
        P.push(pl["id"], False)
        self.assertEqual(self.tv.photos, [calls[1]])  # sinon la copie passerait pour une photo étrangère
        self.assertEqual(P.push(pl["id"], False)["uploads"], 0)

    def test_pair_steps_and_friendly_errors(self):
        real = P.cli.check_reachable
        P.cli.check_reachable = lambda host: {"device": {"name": "Frame"}}
        try:
            seen = []
            self.assertEqual(P.pair(progress=lambda **kw: seen.append(kw["step"])), {"name": "Frame", "host": "tv"})
            self.assertEqual(seen, ["find", "allow"])

            def refuse(host):
                raise P.cli.Fail(P.cli.EXIT_UNAUTHORIZED, "frame-art pair")
            P.cli.connect = refuse
            with self.assertRaisesRegex(P.cli.Fail, "autorisation"):
                P.pair()

            def lost(args):
                raise P.cli.Fail(P.cli.EXIT_UNREACHABLE, "aucune Frame")
            P.cli.resolve_host = lost
            with self.assertRaisesRegex(P.cli.Fail, "introuvable"):
                P.pair()
        finally:
            P.cli.check_reachable = real
