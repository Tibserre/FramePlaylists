import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())  # avant tout import de frame_art : jamais le vrai jeton
from frame_art import cli  # noqa: E402

assert ".config/frame-art" not in str(cli.STATE_DIR)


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


class CommandsTest(unittest.TestCase):
    def test_only_doctor_pair_and_serve_remain(self):
        for gone in ("sync", "rotate", "list"):  # l'ancien mode par périodes est retiré
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cli.main([gone])


class IdentityTest(unittest.TestCase):
    def test_token_only_sent_to_paired_tv(self):
        cli.save_manifest({"images": {}})
        cli.check_identity({"device": {"duid": "uuid:A"}})
        cli.check_identity({"device": {"duid": "uuid:A"}})
        with self.assertRaises(cli.Fail):
            cli.check_identity({"device": {"duid": "uuid:autre"}})


if __name__ == "__main__":
    unittest.main()
