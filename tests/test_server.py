import http.client
import json
import os
import tempfile
import threading
import time
import unittest

os.environ.setdefault("FRAME_PLAYLISTS_HOME", tempfile.mkdtemp())  # avant tout import de frame_art
os.environ.setdefault("FRAME_ART_HOME", tempfile.mkdtemp())
from frame_art import cli, playlists as P, server  # noqa: E402

assert ".config/frame-art" not in str(server.CONFIG), "les tests ne doivent jamais toucher la vraie configuration"


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log, cli.log = cli.log, lambda m: None
        cls.password = server.set_password()
        cls.srv = server.make_server("127.0.0.1", 0)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cli.log = cls.log

    def setUp(self):
        self.srv.fails.clear()
        self.host = f"127.0.0.1:{self.port}"

    def call(self, method, path, body=None, cookie=None, **headers):
        h = {"Host": self.host, "X-Requested-With": server.HEADER, "Content-Type": "application/json", **headers}
        h = {k: v for k, v in h.items() if v is not None}
        if cookie:
            h["Cookie"] = cookie
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=None if body is None else json.dumps(body), headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def login(self):
        r, _ = self.call("POST", "/login", {"password": self.password})
        self.assertEqual(r.status, 200)
        cookie = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";")[0]

    def test_nothing_without_login(self):
        r, page = self.call("GET", "/")
        self.assertEqual(r.status, 200)
        self.assertIn("Mot de passe", page.decode())
        self.assertNotIn("pywebview", page.decode())  # l'interface n'est pas servie avant connexion
        self.assertEqual(self.call("POST", "/api/state", [])[0].status, 401)
        self.assertEqual(self.call("POST", "/api/state", [], cookie=f"{server.COOKIE}=inventé")[0].status, 401)

    def test_login_then_api(self):
        cookie = self.login()
        r, page = self.call("GET", "/", cookie=cookie)
        self.assertIn("FRAME_SERVER", page.decode())
        self.assertIn("script-src 'sha256-", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        r, data = self.call("POST", "/api/state", [], cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertIn("playlists", json.loads(data))
        self.assertTrue(json.loads(self.call("POST", "/api/about", [], cookie=cookie)[1])["server"])
        self.assertEqual(self.call("POST", "/logout", None, cookie=cookie)[0].status, 200)
        self.assertEqual(self.call("POST", "/api/state", [], cookie=cookie)[0].status, 401)

    def test_only_listed_functions(self):
        cookie = self.login()
        for name in ("pick_photos", "import_picked", "check_updates", "open_key_page", "__init__", "tick", "busy", "../state", "nope"):
            self.assertEqual(self.call("POST", f"/api/{name}", [], cookie=cookie)[0].status, 404, name)
        self.assertEqual(self.call("POST", "/api/state", {"pas": "une liste"}, cookie=cookie)[0].status, 404)
        self.assertIn("error", json.loads(self.call("POST", "/api/playlist", [1, 2, 3], cookie=cookie)[1]))
        self.assertEqual(self.call("GET", "/api/state", cookie=cookie)[0].status, 404)
        self.assertEqual(self.call("GET", "/../../etc/passwd", cookie=cookie)[0].status, 404)

    def test_requests_from_another_site_are_refused(self):
        cookie = self.login()
        for headers in ({"Host": "evil.example"}, {"Host": f"evil.example:{self.port}"},  # DNS rebinding
                        {"Origin": "http://evil.example"}, {"X-Requested-With": None}):  # site tiers, formulaire simple
            self.assertEqual(self.call("POST", "/api/state", [], cookie=cookie, **headers)[0].status, 403, headers)
        self.assertEqual(self.call("GET", "/", Host="evil.example")[0].status, 403)
        self.assertEqual(self.call("POST", "/api/state", [], cookie=cookie, Origin=f"http://{self.host}")[0].status, 200)

    def test_password_attempts_are_limited(self):
        for _ in range(server.MAX_FAILS):
            self.assertEqual(self.call("POST", "/login", {"password": "faux"})[0].status, 403)
        r, _ = self.call("POST", "/login", {"password": self.password})  # même le bon est refusé pendant le blocage
        self.assertEqual(r.status, 429)
        self.assertTrue(r.getheader("Retry-After"))
        for bad in (None, [], {"password": 12}, {"password": "x" * 5000}):
            self.srv.fails.clear()
            self.assertEqual(self.call("POST", "/login", bad)[0].status, 403)

    def test_oversized_and_malformed_bodies(self):
        cookie = self.login()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("POST", "/api/state")
        for k, v in (("Host", self.host), ("X-Requested-With", server.HEADER), ("Cookie", cookie), ("Content-Length", str(server.MAX_BODY + 1))):
            c.putheader(k, v)
        c.endheaders()
        self.assertEqual(c.getresponse().status, 413)
        c.close()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/state", body="{pas du json", headers={"Host": self.host, "X-Requested-With": server.HEADER, "Cookie": cookie})
        self.assertEqual(c.getresponse().status, 400)
        c.close()

    def test_password_is_stored_hashed_and_private(self):
        raw = server.CONFIG.read_text(encoding="utf-8")
        self.assertNotIn(self.password, raw)
        self.assertEqual(server.CONFIG.stat().st_mode & 0o777, 0o600)
        self.assertFalse(server.check_password(self.password + "x"))

    def test_server_only_listens_on_the_local_network(self):
        for bad in ("0.0.0.0", "8.8.8.8", "exemple.com"):
            with self.assertRaises(cli.Fail, msg=bad):
                server.make_server(bad, 0)

    def test_schedule_rules_and_tick(self):
        pl = P.create("matin")
        api, sent = self.srv.api, []
        for bad in ([{"playlist": "inconnue", "time": "08:00", "days": [0]}], [{"playlist": pl["id"], "time": "25:00", "days": [0]}],
                    [{"playlist": pl["id"], "time": "08:00", "days": []}], [{"playlist": pl["id"], "time": "08:00", "days": [7]}],
                    "x", [{"playlist": pl["id"], "time": "08:00", "days": [0]}] * (server.MAX_RULES + 1)):
            self.assertIn("error", api.schedule_set(bad), bad)
        self.assertEqual(api.schedule_set([{"playlist": pl["id"], "time": "08:00", "days": [0, 0, 2], "autre": 1}])["rules"],
                         [{"playlist": pl["id"], "time": "08:00", "days": [0, 2]}])
        real = P.push
        try:
            P.push = lambda pid, allow, **kw: sent.append((pid, allow)) or {"needs_confirm": ["X"]}
            api.tick(time.strptime("2026-12-07 08:00", "%Y-%m-%d %H:%M"))  # un lundi
            api.tick(time.strptime("2026-12-08 08:00", "%Y-%m-%d %H:%M"))  # mardi : pas programmé
            api.tick(time.strptime("2026-12-07 08:01", "%Y-%m-%d %H:%M"))
        finally:
            P.push = real
        self.assertEqual(sent, [(pl["id"], False)])  # jamais de suppression sans accord
        self.assertIn("à la main", api.schedule_get()["last"]["error"])


if __name__ == "__main__":
    unittest.main()
