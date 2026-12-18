"""Checks for the issues found in the December 2026 app review."""

from http.client import IncompleteRead
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from draft_room.analysis.ranking_policy import projections_affect_rank
from draft_room.domain.state import chat_moves, default_state, transition
from draft_room.web.library import HASHING, Library, LibraryError
from draft_room.web.openai_api import AccountError, response_text
from draft_room.web.server import App, saved_champions, wait_for_requests


class ReviewFixTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = App("http://127.0.0.1:8765", True, self.root, self.root / "no-grid.sqlite3")
        self.catalog = self.app.catalog

    def test_chat_splits_on_any_subject_and_questions_never_record(self):
        state = default_state()
        self.assertEqual(chat_moves(state, "we ban Ahri and they ban Zed", self.catalog),
                         [("Ahri", "ban", "blue"), ("Zed", "ban", "red")])
        self.assertEqual(chat_moves(state, "they ban Ahri and us ban Zed", self.catalog),
                         [("Ahri", "ban", "red"), ("Zed", "ban", "blue")])
        self.assertEqual(chat_moves(state, "we ban Ahri, opponent bans Zed", self.catalog),
                         [("Ahri", "ban", "blue"), ("Zed", "ban", "red")])
        self.assertEqual(chat_moves(state, "ban Ahri?", self.catalog), [])
        self.assertEqual(chat_moves(state, "pick Jinx or Kaisa?", self.catalog), [])

    def test_projection_gate_follows_validated_final_weights(self):
        policy = {"draft": 0.0, "fearless": 0.0, "shortlist": 1.0, "scouting": {},
                  "final": {"draft": 1.0, "fearless": 0.0}}
        self.assertTrue(projections_affect_rank(policy, 0))
        policy["final"] = {"draft": 0.0, "fearless": 1.0}
        self.assertTrue(projections_affect_rank(policy, 1.5))
        self.assertFalse(projections_affect_rank(policy, 0))

    def test_saved_series_opens_when_the_catalog_lost_a_champion(self):
        library = self.app.library
        library.set_password("Coach", "practice-password")
        owner, _ = library.authenticate("Coach", "practice-password")
        state = default_state()
        transition(state, {"type": "apply", "id": "Ahri"}, self.catalog)
        key = library.create(owner, state)
        stored, revision = library.load(owner, key)
        stored["actions"][0]["id"] = "Newchamp"          # recorded with a newer catalog
        library.save(owner, key, revision, stored)
        self.assertIn("Newchamp", saved_champions(stored))
        opened = self.app.saved_series("/api/series/open", {"id": key}, owner, "")
        self.assertEqual(opened["state"]["actions"][0]["id"], "Newchamp")
        self.assertEqual(self.catalog.name("Newchamp"), "Newchamp")
        self.assertEqual(self.catalog.ensure(["Newchamp", "not an id!", None]), 0)

    def test_cut_off_model_stream_falls_back_to_local_analysis(self):
        with patch("draft_room.web.openai_api._read_stream", side_effect=IncompleteRead(b"partial")):
            with self.assertRaises(AccountError):
                response_text("sk-synthetic-fixture-key", "gpt-5-mini", "instructions", "question")

    def test_stored_api_keys_are_capped(self):
        from draft_room.web import openai_api
        accounts = self.app.accounts
        with patch.object(openai_api, "MAX_KEYS", 3):
            for index in range(5):
                accounts.set_api_key(f"browser-{index}", "sk-synthetic-fixture-key")
        self.assertEqual(list(accounts.api_keys), ["browser-2", "browser-3", "browser-4"])

    def test_only_a_few_password_checks_run_at_once(self):
        library = Library(self.root / "accounts.sqlite3")
        library.set_password("Coach", "practice-password")
        peak = [0]
        active = [0]
        lock = threading.Lock()
        real = __import__("draft_room.web.library", fromlist=["scrypt"]).scrypt

        def counting(*args, **kwargs):
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            try:
                time.sleep(0.05)
                return real(*args, **kwargs)
            finally:
                with lock:
                    active[0] -= 1

        with patch("draft_room.web.library.scrypt", side_effect=counting):
            threads = [threading.Thread(target=lambda: self.assertRaises(
                LibraryError, library.authenticate, "Coach", "wrong-password")) for _ in range(10)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertLessEqual(peak[0], HASHING._initial_value)

    def test_shutdown_waits_for_requests_in_progress(self):
        class Server:
            active = 1
            active_lock = threading.Lock()
        server = Server()
        threading.Timer(0.2, lambda: setattr(server, "active", 0)).start()
        started = time.monotonic()
        self.assertTrue(wait_for_requests(server, 5))
        self.assertGreaterEqual(time.monotonic() - started, 0.15)
        server.active = 1
        self.assertFalse(wait_for_requests(server, 0.1))


if __name__ == "__main__":
    unittest.main()
