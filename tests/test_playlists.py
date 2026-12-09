import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

os.environ["FRAME_PLAYLISTS_HOME"] = tempfile.mkdtemp()
from frame_art import playlists as P  # noqa: E402


def age_library():
    """Vieillit la bibliothèque au-delà du délai de grâce du nettoyage (10 min)."""
    for f in list(P.PHOTOS.glob("*.jpg")) + list(P.THUMBS.glob("*.jpg")):
        os.utime(f, (0, 0))


def img(color, fmt="JPEG"):
    p = Path(tempfile.mkdtemp()) / f"x.{fmt.lower()}"
    Image.new("RGB", (640, 360), color).save(p, fmt)
    return str(p)


class PlaylistTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
