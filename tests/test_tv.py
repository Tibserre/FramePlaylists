import os
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("FRAME_PLAYLISTS_HOME", tempfile.mkdtemp())  # avant tout import de frame_art
os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())
from frame_art import cli, playlists as P  # noqa: E402

assert ".config/frame-art" not in str(cli.STATE_DIR), "les tests ne doivent jamais toucher le vrai jeton de la TV"

NOBODY = SimpleNamespace(host=None)


def info(tv, name="Frame", frame="true"):
    return {"id": tv, "device": {"duid": tv, "name": name, "FrameTVSupport": frame, "PowerState": "on"}}


class TvTest(unittest.TestCase):
    """Un faux réseau : `net` associe une adresse à l'appareil qui y répond."""

    def setUp(self):
        self.net, self.saved = {}, (cli.device_info, cli.ssdp_discover, cli.mdns_discover, cli.log)
        def device_info(host, timeout=4):
            if host not in self.net:
                raise OSError("muet")
            return self.net[host]
        cli.device_info, cli.ssdp_discover, cli.mdns_discover, cli.log = device_info, lambda: list(self.net), lambda: [], lambda m: None
        os.environ.pop("FRAME_HOST", None)
        cli.TOKEN.unlink(missing_ok=True)
        cli.save_manifest({"images": {}})

    def tearDown(self):
        cli.device_info, cli.ssdp_discover, cli.mdns_discover, cli.log = self.saved

    def paired(self, tv, host):
        cli.TOKEN.write_text("123", encoding="utf-8")
        cli.save_manifest({"images": {"a": 1}, "tv_id": tv, "last_host": host})

    def test_new_address_is_found_again(self):
        self.paired("salon", "192.168.1.20")
        self.net = {"192.168.1.57": info("salon")}
        self.assertEqual(cli.resolve_host(NOBODY), "192.168.1.57")

    def test_old_address_taken_by_another_device_is_not_trusted(self):
        self.paired("salon", "192.168.1.20")
        self.net = {"192.168.1.20": info("chambre"), "192.168.1.57": info("salon")}
        self.assertEqual(cli.resolve_host(NOBODY), "192.168.1.57")

    def test_paired_tv_is_picked_among_several(self):
        self.paired("salon", "192.168.1.99")
        self.net = {"192.168.1.20": info("chambre"), "192.168.1.21": info("salon"), "192.168.1.22": info("tv", frame="false")}
        self.assertEqual(cli.resolve_host(NOBODY), "192.168.1.21")
        self.assertEqual([(f["host"], f["paired"]) for f in P.tv_frames()["frames"]],
                         [("192.168.1.20", False), ("192.168.1.21", True)])

    def test_several_unpaired_frames_ask_for_a_choice(self):
        self.net = {"192.168.1.20": info("chambre", "Chambre"), "192.168.1.21": info("salon", "Salon")}
        with self.assertRaises(cli.Fail) as e:
            cli.resolve_host(NOBODY)
        self.assertEqual(e.exception.code, cli.EXIT_CONFIG)
        self.assertIn("Chambre (192.168.1.20)", str(e.exception))
        self.assertFalse(P.tv_status()["online"])

    def test_only_another_frame_answers(self):
        self.paired("salon", "192.168.1.20")
        self.net = {"192.168.1.30": info("chambre")}
        with self.assertRaises(cli.Fail) as e:
            cli.resolve_host(NOBODY)
        self.assertEqual(e.exception.code, cli.EXIT_UNREACHABLE)

    def test_manual_address_must_be_a_local_frame(self):
        self.net = {"192.168.1.20": info("salon"), "192.168.1.21": info("tv", frame="false"), "8.8.8.8": info("x")}
        for bad in ("8.8.8.8", "127.0.0.1", "exemple.com", "192.168.1.21", "192.168.1.20/../x", ""):
            with self.assertRaises(cli.Fail, msg=bad):
                P.tv_use(bad)
        self.assertEqual(P.tv_use(" 192.168.1.20 ")["host"], "192.168.1.20")
        self.assertEqual(cli.resolve_host(NOBODY), "192.168.1.20")
        with self.assertRaises(cli.Fail):
            P.pair(host="8.8.8.8")

    def test_manual_address_cannot_point_the_token_at_another_tv(self):
        self.paired("salon", "192.168.1.20")
        self.net = {"192.168.1.30": info("chambre")}
        with self.assertRaises(cli.Fail) as e:
            P.tv_use("192.168.1.30")
        self.assertEqual(e.exception.code, cli.EXIT_UNAUTHORIZED)
        self.assertEqual(cli.load_manifest()["last_host"], "192.168.1.20")

    def test_forget_removes_token_and_tracking_only(self):
        self.paired("salon", "192.168.1.20")
        pl = P.create("gardée")
        P.tv_forget()
        self.assertFalse(cli.TOKEN.exists())
        self.assertEqual(cli.load_manifest(), {"images": {}})
        self.assertIn(pl["id"], [p["id"] for p in P.load()["playlists"]])


if __name__ == "__main__":
    unittest.main()
