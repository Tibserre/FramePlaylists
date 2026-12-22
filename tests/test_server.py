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

    def test_busy_port_is_explained_and_keeps_the_password(self):
        import argparse
        before = server.load_config()["password"]
        args = argparse.Namespace(bind="127.0.0.1", port=self.srv.server_address[1], allow_host=None, cert=None, key=None, reset_password=True)
        with self.assertRaisesRegex(cli.Fail, "--port"):
            server.serve(args)
        self.assertEqual(server.load_config()["password"], before)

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
        self.assertEqual(self.call("POST", "/api/state", {"pas": "une liste"}, cookie=cookie)[0].status, 400)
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

    def announce(self, path, size, cookie=None):
        """Annonce un corps de `size` octets sans l'envoyer : le serveur doit répondre sans l'attendre."""
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("POST", path)
        for k, v in (("Host", self.host), ("X-Requested-With", server.HEADER), ("Cookie", cookie or ""), ("Content-Length", str(size))):
            c.putheader(k, v)
        c.endheaders()
        status = c.getresponse().status
        c.close()
        return status

    def test_bodies_are_bounded_before_being_read(self):
        cookie = self.login()
        self.assertEqual(self.announce("/api/import_data", server.MAX_BODY), 401)  # pas connecté : rien n'est lu
        self.assertEqual(self.announce("/login", server.SMALL_BODY + 1), 413)
        self.assertEqual(self.announce("/api/nope", server.MAX_BODY, cookie), 404)
        self.assertEqual(self.announce("/api/state", server.SMALL_BODY + 1, cookie), 413)  # 64 Mo : import_data seulement
        self.assertEqual(self.announce("/api/import_data", server.MAX_BODY + 1, cookie), 413)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/state", body="{pas du json", headers={"Host": self.host, "X-Requested-With": server.HEADER, "Cookie": cookie})
        self.assertEqual(c.getresponse().status, 400)
        c.close()

    def test_one_device_cannot_take_every_connection(self):
        import socket
        idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(server.MAX_PER_CLIENT)]
        try:
            time.sleep(0.3)
            extra = socket.create_connection(("127.0.0.1", self.port))
            extra.settimeout(5)
            extra.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            try:
                self.assertEqual(extra.recv(100), b"")  # fermée d'emblée
            except ConnectionError:
                pass
            extra.close()
        finally:
            for s in idle:
                s.close()
        time.sleep(0.3)
        self.assertEqual(self.call("GET", "/")[0].status, 200)  # les places sont rendues

    @unittest.skipUnless(__import__("shutil").which("openssl"), "openssl absent")
    def test_tls_handshake_does_not_block_other_clients(self):
        import socket, ssl, subprocess
        d = tempfile.mkdtemp()
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost",
                        "-keyout", f"{d}/k.pem", "-out", f"{d}/c.pem"], check=True, capture_output=True)
        srv = server.make_server("127.0.0.1", 0, cert=f"{d}/c.pem", key=f"{d}/k.pem")
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        silent = socket.create_connection(("127.0.0.1", port))  # se connecte et n'envoie jamais rien
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # certificat de test auto-signé
            c = http.client.HTTPSConnection("127.0.0.1", port, timeout=5, context=ctx)
            c.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            r = c.getresponse()
            self.assertEqual(r.status, 200)
            r.read()
            c.request("POST", "/login", body=json.dumps({"password": self.password}),
                      headers={"Host": f"127.0.0.1:{port}", "X-Requested-With": server.HEADER})
            self.assertIn("Secure", c.getresponse().getheader("Set-Cookie"))
            c.close()
        finally:
            silent.close()
            srv.shutdown()
            srv.server_close()

    def test_password_is_stored_hashed_and_private(self):
        raw = server.CONFIG.read_text(encoding="utf-8")
        self.assertNotIn(self.password, raw)
        self.assertEqual(server.CONFIG.stat().st_mode & 0o777, 0o600)
        self.assertFalse(server.check_password(self.password + "x"))

    def test_server_only_listens_on_the_local_network(self):
        for bad in ("0.0.0.0", "8.8.8.8", "exemple.com"):
            with self.assertRaises(cli.Fail, msg=bad):
                server.make_server(bad, 0)

    def test_schedule_periods_and_tick(self):
        winter, valentine = P.create("hiver")["id"], P.create("saint-valentin")["id"]
        api, sent, how = self.srv.api, [], []
        ok = {"playlist": winter, "start": "12-01", "end": "02-28"}
        for bad in ([{**ok, "playlist": "inconnue"}], [{**ok, "start": "02-30"}], [{**ok, "end": "13-01"}], [{**ok, "end": "1-1"}],
                    [{"playlist": winter}], [{**ok, "interval": 7}], "x", [ok] * (server.MAX_RULES + 1)):
            self.assertIn("error", api.schedule_set(bad), bad)
        # l'ordre et le rythme sont ceux de la période (à défaut, ceux de la playlist au moment de l'ajout)
        day = lambda md: server.effective(api.schedule_get()["rules"], server.doy(md))
        r = api.schedule_set([{**ok, "autre": 1}, {"playlist": valentine, "start": "02-14", "end": "02-14", "shuffle": False, "interval": 15}])
        self.assertEqual(r["rules"], [{**ok, "track": 0, "shuffle": True, "interval": 60},
                                      {"playlist": valentine, "start": "02-14", "end": "02-14", "track": 1, "shuffle": False, "interval": 15}])
        self.assertEqual(day("02-14"), 0)  # la piste du dessus l'emporte : ici l'hiver cache la Saint-Valentin
        # sur une même piste, deux périodes peuvent se suivre mais pas se chevaucher
        self.assertIn("chevauchent", api.schedule_set([{**ok, "track": 0}, {**ok, "start": "02-01", "end": "03-01", "track": 0}])["error"])
        self.assertIn("error", api.schedule_set([{**ok, "track": -1}]))
        two = api.schedule_set([{**ok, "track": 5}, {**ok, "start": "03-01", "end": "03-31", "track": 5}])["rules"]
        self.assertEqual([x["track"] for x in two], [0, 0])  # les pistes vides sont resserrées
        r = api.schedule_set([{**r["rules"][1], "track": 0}, {**r["rules"][0], "track": 1}])  # la Saint-Valentin passe au-dessus
        self.assertEqual(r["bars"][1], [336, 90, 1])  # du 1er décembre au 28 février, par-dessus le Nouvel An
        self.assertEqual([day(d) for d in ("11-30", "12-01", "01-10", "02-13", "02-14", "02-15", "02-28", "02-29")],
                         [None, 1, 1, 1, 0, 1, 1, None])  # le jour précis, placé au-dessus, passe devant la saison, puis elle revient
        self.assertEqual([seg for seg in r["strip"] if seg[2] == 0], [[45, 45, 0]])
        real, fail = P.push, []
        at = lambda text: time.strptime(text, "%Y-%m-%d %H:%M")
        try:
            def push(pid, allow, **kw):
                sent.append((pid, allow)); how.append((kw["shuffle"], kw["interval"]))
                if fail:
                    raise cli.Fail(cli.EXIT_UNREACHABLE, "Télé introuvable.")
                return {}
            P.push = push
            api.tick(at("2027-02-13 08:00")); api.tick(at("2027-02-13 08:01"))  # une seule fois par période
            fail.append(1)
            api.tick(at("2027-02-14 00:00")); api.tick(at("2027-02-14 00:05"))  # télé éteinte : pas d'acharnement
            self.assertIn("introuvable", api.schedule_get()["last"]["error"])
            fail.clear()
            api.tick(at("2027-02-14 00:11")); api.tick(at("2027-02-14 09:00"))  # nouvel essai dix minutes plus tard
            api.tick(at("2027-02-15 00:00"))  # retour à l'hiver
            api.tick(at("2027-03-01 00:00"))  # plus aucune période : on ne touche pas à la télé
        finally:
            P.push = real
        self.assertEqual(sent, [(winter, False), (valentine, False), (valentine, False), (winter, False)])  # jamais de suppression sans accord
        self.assertEqual(how, [(True, 60), (False, 15), (False, 15), (True, 60)])  # chaque période avec ses propres réglages
        P.delete(valentine)  # playlist supprimée : sa période disparaît
        self.assertEqual(len(api.schedule_get()["rules"]), 1)


class LanIpTest(unittest.TestCase):
    def test_a_vpn_on_the_default_route_does_not_hide_the_local_address(self):
        routes = {"192.0.2.1": "100.64.0.1", "192.168.1.1": "192.168.1.28"}  # route par défaut : le VPN
        class Probe:
            def __init__(self, *a): pass
            def connect(self, addr): self.ip = routes.get(addr[0], "100.64.0.1")
            def getsockname(self): return (self.ip, 0)
            def close(self): pass
        real = server.socket.socket
        server.socket.socket = Probe
        try:
            self.assertEqual(server.lan_ip(), "192.168.1.28")
            routes.pop("192.168.1.1")
            self.assertEqual(server.lan_ip(), "100.64.0.1")  # aucun réseau local deviné : l'adresse refusée, avec son message
        finally:
            server.socket.socket = real


if __name__ == "__main__":
    unittest.main()
