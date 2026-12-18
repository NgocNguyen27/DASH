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
        self.assertEqual(body, {"error": "Draft Room hit an internal error. Try again."})
        logged.assert_called_once()

    def test_superseded_analysis_is_marked_in_409_body(self):
        status, body = self.post("/api/series/analysis", {"id": "x", "revision": 0})
        self.assertEqual(status, 409)
        self.assertIs(body["superseded"], True)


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
