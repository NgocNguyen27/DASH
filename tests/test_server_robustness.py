import http.client
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from draft_room.domain.state import default_state
from draft_room.web.library import Library, LibraryError
from draft_room.web.server import App, Handler, SupersededAnalysis


class StubLibrary:
    def user(self, token):
        return "Coach"


class StubApp:
    library = StubLibrary()
    secure = False
    frame_ancestors = ""
    trust_proxy = False

    def draft(self, data, browser):
        raise IndexError("list index out of range")

    def saved_series(self, path, data, owner, browser):
        raise SupersededAnalysis()


class HandlerErrorTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        port = self.server.server_port
        self.server.app = StubApp()
        self.server.app.origin = f"http://127.0.0.1:{port}"
        self.server.app.host = f"127.0.0.1:{port}"
        self.server.app.hosts = {self.server.app.host}
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.shutdown)

    def post(self, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(conn.close)
        payload = json.dumps(body).encode()
        conn.request("POST", path, payload, {"Content-Type": "application/json", "Origin": self.server.app.origin})
        response = conn.getresponse()
        return response.status, json.loads(response.read())

    def test_unexpected_exception_returns_generic_json_500(self):
        with patch("draft_room.web.server.traceback.print_exc") as logged:
            status, body = self.post("/api/draft", {"state": {}})
        self.assertEqual(status, 500)
        self.assertEqual(body, {"error": "LeDAR hit an internal error. Try again."})
        logged.assert_called_once()

    def test_superseded_analysis_is_marked_in_409_body(self):
        status, body = self.post("/api/series/analysis", {"id": "x", "revision": 0})
        self.assertEqual(status, 409)
        self.assertIs(body["superseded"], True)


class HostedServerTests(unittest.TestCase):
    """A hosted app behind a TLS reverse proxy, with one provisioned account."""

    def serve(self, origin, **options):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.app = App(origin, True, root, root / "no-grid.sqlite3", state=root / "state", **options)
        server.app.library.set_password("Coach", "practice-password")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return server

    def request(self, server, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.addCleanup(conn.close)
        headers = {"Host": "ledar.example.com", **(headers or {})}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers = {"Content-Type": "application/json", "Origin": server.app.origin, **headers}
        conn.request(method, path, payload, headers)
        response = conn.getresponse()
        return response, json.loads(response.read() or b"null")

    def login(self, server, password, client="203.0.113.7"):
        return self.request(server, "POST", "/api/account/login", {"username": "Coach", "password": password},
                            {"X-Forwarded-For": f"198.51.100.1, {client}"})

    def test_state_lives_apart_from_data_and_cookies_are_secure(self):
        server = self.serve("https://ledar.example.com", trust_proxy=True)
        self.assertTrue((Path(server.app.library.path).parent.name == "state"))
        response, body = self.login(server, "practice-password")
        self.assertEqual(response.status, 200)
        self.assertEqual(body["user"], "Coach")
        cookie = response.getheader("Set-Cookie")
        self.assertIn("Secure", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertIn("max-age=", response.getheader("Strict-Transport-Security"))
        self.assertIn("frame-ancestors 'none'", response.getheader("Content-Security-Policy"))

    def test_embedding_uses_partitioned_cookies_and_allows_the_parent(self):
        server = self.serve("https://ledar.example.com", trust_proxy=True, frame_ancestors="https://huggingface.co")
        response, _ = self.login(server, "practice-password")
        cookie = response.getheader("Set-Cookie")
        self.assertIn("SameSite=None", cookie)
        self.assertIn("Partitioned", cookie)
        self.assertIn("Secure", cookie)
        self.assertIn("frame-ancestors https://huggingface.co;", response.getheader("Content-Security-Policy"))

    def test_unknown_hosts_and_origins_are_rejected(self):
        server = self.serve("https://ledar.example.com")
        response, _ = self.request(server, "GET", "/api/account", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        response, _ = self.request(server, "POST", "/api/account/login", {"username": "Coach", "password": "x" * 8},
                                   {"Origin": "https://evil.example"})
        self.assertEqual(response.status, 403)
        # Without trust_proxy the forwarded host header is ignored.
        response, _ = self.request(server, "GET", "/api/account",
                                   headers={"Host": "internal:7860", "X-Forwarded-Host": "ledar.example.com"})
        self.assertEqual(response.status, 403)
        proxied = self.serve("https://ledar.example.com", trust_proxy=True)
        response, _ = self.request(proxied, "GET", "/api/account",
                                   headers={"Host": "internal:7860", "X-Forwarded-Host": "ledar.example.com"})
        self.assertEqual(response.status, 200)

    def test_repeated_failed_sign_ins_are_slowed_down(self):
        server = self.serve("https://ledar.example.com", trust_proxy=True)
        for _ in range(8):
            response, _ = self.login(server, "wrong-password")
            self.assertEqual(response.status, 401)
        response, body = self.login(server, "practice-password")
        self.assertEqual(response.status, 429)
        self.assertIn("Too many sign-in attempts", body["error"])
        server.app.logins.window = 0
        response, _ = self.login(server, "practice-password")
        self.assertEqual(response.status, 200)

    def test_client_limit_applies_across_usernames(self):
        server = self.serve("https://ledar.example.com", trust_proxy=True)
        server.app.logins.limits["client"] = 3
        for name in ("alpha", "bravo", "charlie"):
            response, _ = self.request(server, "POST", "/api/account/login", {"username": name, "password": "x" * 8},
                                       {"X-Forwarded-For": "203.0.113.9"})
            self.assertEqual(response.status, 401)
        response, _ = self.login(server, "practice-password", client="203.0.113.9")
        self.assertEqual(response.status, 429)
        response, _ = self.login(server, "practice-password", client="203.0.113.10")
        self.assertEqual(response.status, 200)


class AnalysisQueueTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        library = Library(root / "series.sqlite3")
        library.set_password("Coach", "practice-password")
        self.owner, _ = library.authenticate("Coach", "practice-password")
        self.app = App("http://127.0.0.1:8765", True, root, root / "no-grid.sqlite3")
        self.key = self.app.saved_series("/api/series/create", {"config": default_state()["config"]}, self.owner, "")["seriesId"]
        self.release = threading.Event()
        self.calls = 0

        def full_state(state):
            self.calls += 1
            if self.calls == 1:
                self.release.wait(10)
            return {"analysis": {"call": self.calls}, "playerPools": {}, "report": ""}

        patcher = patch.object(self.app, "full_state", side_effect=full_state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start(self, results, name):
        def run():
            try:
                results[name] = self.app.saved_series("/api/series/analysis", {"id": self.key, "revision": 0},
                                                      self.owner, "")
            except LibraryError as error:
                results[name] = error
        thread = threading.Thread(target=run)
        thread.start()
        return thread

    def wait_for_users(self, count):
        slot_key = (self.owner, self.key)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with self.app._analysis_guard:
                slot = self.app._analysis_slots.get(slot_key)
                if slot and slot["users"] == count:
                    return
            time.sleep(0.01)
        self.fail(f"Expected {count} queued analyses.")

    def test_waiting_analysis_is_skipped_when_a_newer_one_arrives(self):
        results = {}
        threads = [self.start(results, "running")]
        self.wait_for_users(1)
        threads.append(self.start(results, "stale"))
        self.wait_for_users(2)
        threads.append(self.start(results, "latest"))
        self.wait_for_users(3)
        self.release.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(results["running"]["analysis"], {"call": 1})
        self.assertIsInstance(results["stale"], SupersededAnalysis)
        self.assertEqual(results["stale"].status, 409)
        self.assertEqual(results["latest"]["analysis"], {"call": 2})
        self.assertEqual(self.calls, 2)
        self.assertEqual(self.app._analysis_slots, {})

    def test_waiting_analysis_is_skipped_when_the_series_changes(self):
        results = {}
        threads = [self.start(results, "running")]
        self.wait_for_users(1)
        threads.append(self.start(results, "waiting"))
        self.wait_for_users(2)
        move = {"type": "apply", "id": "Ahri", "kind": "ban", "side": "blue"}
        self.app.saved_series("/api/series/action", {"id": self.key, "revision": 0, "operation": move}, self.owner, "")
        self.release.set()
        for thread in threads:
            thread.join(10)
        self.assertNotIsInstance(results["waiting"], SupersededAnalysis)
        self.assertIsInstance(results["waiting"], LibraryError)
        self.assertEqual(results["waiting"].status, 409)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.app._analysis_slots, {})


if __name__ == "__main__":
    unittest.main()
