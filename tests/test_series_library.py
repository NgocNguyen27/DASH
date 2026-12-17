import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from draft_room.domain.state import default_state
from draft_room.web.library import Library, LibraryError
from draft_room.web.server import App, champion_win_records


class SeriesLibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "series.sqlite3"
        self.library = Library(self.path)
        self.library.set_password("Coach", "practice-password")
        self.library.set_password("Scout", "scouting-password")
        self.owner, self.token = self.library.authenticate("Coach", "practice-password")
        self.other, _ = self.library.authenticate("Scout", "scouting-password")

    def test_login_and_sign_out(self):
        account, token = Library(self.path).authenticate("coach", "practice-password")
        self.assertEqual(account, self.owner)
        self.assertNotEqual(token, self.token)
        self.assertEqual(self.library.user(token), self.owner)
        self.library.sign_out(token)
        self.assertIsNone(self.library.user(token))
        with self.assertRaises(LibraryError) as error:
            self.library.authenticate("Coach", "incorrect-password")
        self.assertEqual(error.exception.status, 401)

    def test_series_is_private_persistent_and_versioned(self):
        state = default_state()
        key = self.library.create(self.owner, state)
        self.assertEqual(self.library.list(self.other), [])
        with self.assertRaises(LibraryError) as error:
            self.library.load(self.other, key)
        self.assertEqual(error.exception.status, 404)
        self.assertEqual(self.library.list(self.owner)[0]["phase"], "Game 1 · First bans")
        state["config"]["plannedPick"] = "Azir"
        self.assertEqual(self.library.save(self.owner, key, 0, state), 1)
        self.assertEqual(Library(self.path).load(self.owner, key), (state, 1))
        with self.assertRaises(LibraryError) as error:
            self.library.save(self.owner, key, 0, default_state())
        self.assertEqual(error.exception.status, 409)

    def test_board_requests_leave_scouting_to_the_analysis_endpoint(self):
        root = self.path.parent
        app = App("http://127.0.0.1:8765", True, root, root / "no-grid.sqlite3")
        config = default_state()["config"]
        with patch.object(app, "full_state") as analyze:
            setup = app.bootstrap("", setup_only=True)
            self.assertIn("compositionTraits", setup)
            new = app.saved_series("/api/series/create", {"config": config}, self.owner, "")
            key = new["seriesId"]
            opened = app.saved_series("/api/series/open", {"id": key}, self.owner, "")
            self.assertNotIn("analysis", opened)
            move = {"type": "apply", "id": "Ahri", "kind": "ban", "side": "blue"}
            data = {"id": key, "revision": 0, "operation": move}
            updated = app.saved_series("/api/series/action", data, self.owner, "")
            self.assertEqual(updated["revision"], 1)
            self.assertEqual(updated["state"]["actions"][0]["id"], "Ahri")
            with self.assertRaises(LibraryError) as stale:
                app.saved_series("/api/series/analysis", data, self.owner, "")
            self.assertEqual(stale.exception.status, 409)
            analyze.assert_not_called()
            analyze.return_value = {"analysis": {"draftScore": {}}, "playerPools": {}, "report": ""}
            result = app.saved_series("/api/series/analysis", {**data, "revision": 1}, self.owner, "")
            self.assertEqual(result["analysis"], analyze.return_value["analysis"])
            analyze.assert_called_once_with(updated["state"])

    def test_player_win_records_count_losses_and_skip_unknown_results(self):
        appearances = [("Ornn", 1), ("Ornn", 0), ("Ornn", 1), ("Ornn", None), ("Gnar", None)]
        self.assertEqual(champion_win_records(appearances), {"Ornn": [2, 3]})
