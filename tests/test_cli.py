import datetime as dt
import io
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())  # avant tout import de frame_art : jamais le vrai jeton
from frame_art import cli  # noqa: E402

assert ".config/frame-art" not in str(cli.STATE_DIR)


class PeriodTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "frame.toml").write_text(
            '[default]\nfolder = "d"\nmode = "fixed"\n'
            '[[period]]\nname = "noel"\nfrom = 2026-12-01\nto = 2026-12-31\nfolder = "n"\nmode = "rotate"\n'
        )
        self.cfg = cli.load_config(self.dir / "frame.toml")

    def test_active_period_bounds_inclusive(self):
        self.assertEqual(cli.active_period(self.cfg, dt.date(2026, 12, 1))["name"], "noel")
        self.assertEqual(cli.active_period(self.cfg, dt.date(2026, 12, 31))["name"], "noel")

    def test_default_fallback(self):
        self.assertEqual(cli.active_period(self.cfg, dt.date(2027, 1, 1))["name"], "default")

    def test_bad_mode_rejected(self):
        (self.dir / "bad.toml").write_text('[default]\nfolder = "d"\nmode = "shuffle"\n')
        with self.assertRaises(cli.Fail):
            cli.load_config(self.dir / "bad.toml")


class JpegTest(unittest.TestCase):
    def _save(self, size, fmt):
        p = Path(tempfile.mkdtemp()) / f"x.{fmt.lower()}"
        Image.new("RGB", size, (10, 20, 30)).save(p, fmt)
        return p

    def test_small_jpeg_passthrough(self):
        p = self._save((800, 600), "JPEG")
        self.assertEqual(cli.to_jpeg(p), p.read_bytes())

    def test_rotated_jpeg_is_straightened(self):
        p = Path(tempfile.mkdtemp()) / "r.jpg"
        im = Image.new("RGB", (800, 400), (10, 20, 30))
        exif = im.getexif()
        exif[0x0112] = 6  # « à tourner d'un quart de tour »
        im.save(p, "JPEG", exif=exif)
        out = Image.open(io.BytesIO(cli.to_jpeg(p)))
        self.assertEqual((out.size, out.getexif().get(0x0112, 1)), ((400, 800), 1))

    def test_png_converted_and_big_resized(self):
        for p in (self._save((800, 600), "PNG"), self._save((6000, 4000), "JPEG")):
            im = Image.open(io.BytesIO(cli.to_jpeg(p)))
            self.assertEqual(im.format, "JPEG")
            self.assertLessEqual(im.width, cli.MAX_W)
            self.assertLessEqual(im.height, cli.MAX_H)


class IdentityTest(unittest.TestCase):
    def test_token_only_sent_to_paired_tv(self):
        cli.save_manifest({"images": {}})
        cli.check_identity({"device": {"duid": "uuid:A"}})
        cli.check_identity({"device": {"duid": "uuid:A"}})
        with self.assertRaises(cli.Fail):
            cli.check_identity({"device": {"duid": "uuid:autre"}})


if __name__ == "__main__":
    unittest.main()
