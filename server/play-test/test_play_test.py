"""python3 -m unittest discover server/play-test"""
import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import play_test

OURS = {"Origin": play_test.ORIGIN, "Content-Type": "application/json"}


class PlayTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        play_test.DB = os.path.join(self.dir.name, "signups.db")
        play_test.MAX_PER_DAY = 300
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), play_test.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.dir.cleanup()

    def send(self, body, headers=OURS, method="POST", path="/play-test/join"):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        c.request(method, path, body if isinstance(body, (str, bytes)) else json.dumps(body), headers)
        r = c.getresponse()
        text = r.read()
        c.close()
        return r.status, text

    def rows(self):
        return play_test.connect().execute("select email, state from signups order by id").fetchall()

    def test_saves_an_address(self):
        self.assertEqual(self.send({"email": " Ana.Perez+x@Example.com "})[0], 202)
        self.assertEqual(self.rows(), [("ana.perez+x@example.com", "waiting")])

    def test_a_known_address_gets_the_same_answer(self):
        self.assertEqual(self.send({"email": "a@example.com"}), self.send({"email": "A@example.com"}))
        self.assertEqual(len(self.rows()), 1)

    def test_refuses_what_is_not_an_address(self):
        bad = ["", "a", "a@b", "a@@b.com", "a b@c.com", "a@b.com\nBcc: x@y.com", "a@b.com,c@d.com",
               "<a@b.com>", "=1@b.com", ".a@b.com", "a..b@c.com", "a@-b.com", "a@b.com;", "x" * 65 + "@b.com",
               "ñ@b.com", None, 3, ["a@b.com"], {"a": 1}]
        for value in bad:
            self.assertEqual(self.send({"email": value})[0], 400, value)
        for raw in ("{", "[]", "null", '"a@b.com"', b"\xff\xfe"):
            self.assertEqual(self.send(raw)[0], 400, raw)
        self.assertEqual(self.rows(), [])

    def test_a_robot_is_told_nothing_and_not_saved(self):
        self.assertEqual(self.send({"email": "a@example.com", "website": "x"})[0], 202)
        self.assertEqual(self.rows(), [])

    def test_other_sites_and_forms_are_refused(self):
        body = {"email": "a@example.com"}
        self.assertEqual(self.send(body, {**OURS, "Origin": "https://example.com"})[0], 403)
        self.assertEqual(self.send(body, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.send(body, {**OURS, "Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.send({"email": "a@example.com", "x": "y" * 2000})[0], 413)
        self.assertEqual(self.rows(), [])

    def test_nothing_can_be_read_from_the_web(self):
        self.send({"email": "a@example.com"})
        for method in ("GET", "HEAD", "PUT", "DELETE", "OPTIONS"):
            for path in ("/play-test/join", "/", "/signups.db"):
                status, text = self.send("", OURS, method, path)
                self.assertGreaterEqual(status, 400)
                self.assertNotIn(b"example.com", text)
        self.assertEqual(self.send({"email": "b@example.com"}, path="/other")[0], 404)

    def test_the_days_limit(self):
        play_test.MAX_PER_DAY = 2
        self.assertEqual([self.send({"email": f"{i}@example.com"})[0] for i in range(3)], [202, 202, 429])
        self.assertEqual(self.send({"email": "0@example.com"})[0], 202)

    def test_the_file_is_private(self):
        self.send({"email": "a@example.com"})
        self.assertEqual(stat.S_IMODE(os.stat(play_test.DB).st_mode), 0o600)

    def test_commands(self):
        self.send({"email": "a@example.com"})
        self.send({"email": "b@example.com"})
        run = lambda *a: subprocess.run([sys.executable, play_test.__file__, *a], capture_output=True, text=True,
                                        env={**os.environ, "PLAY_TEST_DB": play_test.DB})
        self.assertIn("a@example.com\twaiting", run("list").stdout)
        self.assertEqual(run("state", "1", "invited").returncode, 0)
        self.assertEqual(run("state", "9", "invited").returncode, 1)
        self.assertEqual(run("state", "1", "nonsense").returncode, 2)
        self.assertEqual(self.rows()[0][1], "invited")
        self.assertEqual(run("delete", "A@example.com").returncode, 0)
        with open(play_test.DB, "rb") as f:
            self.assertNotIn(b"a@example.com", f.read())
        run("purge")
        self.assertEqual(self.rows(), [])

    def test_watch_tells_ids_and_never_addresses(self):
        self.send({"email": "a@example.com"})
        self.send({"email": "b@example.com"})
        subprocess.run([sys.executable, play_test.__file__, "state", "1", "invited"], check=True, capture_output=True,
                       env={**os.environ, "PLAY_TEST_DB": play_test.DB})
        p = subprocess.Popen([sys.executable, play_test.__file__, "watch"], stdout=subprocess.PIPE, text=True,
                             env={**os.environ, "PLAY_TEST_DB": play_test.DB})
        try:
            self.assertEqual(p.stdout.readline(), "waiting 2\n")
            self.send({"email": "c@example.com"})
            self.assertEqual(p.stdout.readline(), "waiting 3\n")
        finally:
            p.kill()
            p.communicate()


if __name__ == "__main__":
    unittest.main()
