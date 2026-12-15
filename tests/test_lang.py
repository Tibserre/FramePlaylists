import os
import re
import tempfile
import unittest
from pathlib import Path

# avant tout import de frame_art : sinon les tests écrivent dans les vrais dossiers de l'utilisateur
os.environ.setdefault("FRAME_PLAYLISTS_HOME", tempfile.mkdtemp())
os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())
os.environ.setdefault("FRAME_PLAYLISTS_CACHE", tempfile.mkdtemp())
from frame_art import app, museum  # noqa: E402

UI = (Path(app.__file__).parent / "ui" / "index.html").read_text(encoding="utf-8")
EN = dict(re.findall(r'"((?:[^"\\]|\\.)+)": "((?:[^"\\]|\\.)*)"', UI[UI.index("const EN = {"):UI.index("const PATTERNS")]))


class LangTest(unittest.TestCase):
    def test_language_is_saved_and_checked(self):
        self.assertNotIn(str(Path.home() / ".config"), str(app.SETTINGS))
        api = app.Api()
        self.assertEqual(api.about()["lang"], "")
        self.assertIn("error", api.set_lang("../x"))
        self.assertEqual(api.set_lang("en"), {})
        self.assertEqual(api.about()["lang"], "en")

    def test_the_tour_is_shown_once(self):
        api = app.Api()
        self.assertFalse(api.about()["welcomed"])
        self.assertEqual(api.seen("welcomed"), {})
        self.assertIn("error", api.seen("lang"))  # seuls les réglages prévus s'écrivent
        self.assertTrue(api.about()["welcomed"])
        self.assertFalse(api.about()["museum_hint"])
        self.assertEqual(api.about()["lang"], "en")  # la langue choisie n'est pas écrasée

    def test_english_table_is_usable(self):
        self.assertGreater(len(EN), 200)
        for fr, en in EN.items():
            used = [int(i) for i in re.findall(r"\{(\d)\}", en)]
            self.assertLess(max(used, default=-1), fr.count("{}"), fr)  # pas de {2} s'il n'y a que deux morceaux
        for name in [*museum.STYLES, *museum.SUBJECTS, *museum.PERIODS]:  # les filtres viennent du moteur, en français
            self.assertTrue(name in EN or name.isascii(), name)
        for s in museum.SERVICES.values():
            self.assertIn(s["note"], EN)
            self.assertIn(s["how"], EN)


if __name__ == "__main__":
    unittest.main()
