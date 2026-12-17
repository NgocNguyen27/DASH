import json
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from draft_room.analysis.coach import score_options
from draft_room.analysis.match_model import grid_database_signature
from draft_room.analysis.responses import Demand, ResponseHistory, VERSION
from draft_room.analysis.rotation import rotation_lines
from draft_room.backtests.responses import snapshots
from draft_room.domain.champions import Catalog
from draft_room.domain.state import default_state, other, schedule, validate
from draft_room.grid.responses import load_responses
from draft_room.web.server import App


def fixture(day, name="a", star="Vi"):
    return SimpleNamespace(a=name, b="b", day=day, patch="16.1", key=day + name,
                           lineup_a=tuple(zip("12345", ("Ornn", star, "Ahri", "Ashe", "Lulu"))),
                           lineup_b=tuple(zip("67890", ("Gnar", "Viego", "Azir", "Jinx", "Rell"))))


class ResponseTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root / "champions.json")
        self.state = default_state()
        self.state["config"].update(team="A", opponent="B", rotation=True, responses=True, source="grid")
        self.history = ResponseHistory()
        order = schedule("blue")
        for i in range(8):
            self.history.add(fixture(str(i)), [dict(move, id=cid) for move, cid in zip(
                order, ["Gnar", "Ornn", "Sejuani", "Rakan", "Ivern", "Braum", "Vi", "Jinx", "Rell",
                        "Lulu", "Ashe", "Viego", "Gwen", "Aatrox", "Gragas", "Poppy", "Azir", "Ahri",
                        "Renekton", "Jax"])])
        self.data = self.history.snapshot()
        self.empty = dict(picks=Counter(), bans=Counter(), games=0, ban_games=0)

    def test_order_and_player_evidence_change_scores(self):
        model = Demand(self.data, self.state)
        own, matched = model.scores(6, 0, "Braum")
        self.assertGreater(matched["Vi"], 0)
        self.assertFalse(model.scores(6, 0, "Rell")[1])
        stripped = Demand({**self.data, "pools": {}}, self.state)
        self.assertGreater(own["Vi"], stripped.scores(6, 0, "Braum")[0]["Vi"])
        ban, _ = model.scores(0, 0, None)
        self.assertGreater(ban["Gnar"], stripped.scores(0, 0, None)[0]["Gnar"])

    def test_latest_full_lineup_and_transfer(self):
        changed = fixture("9", name="c", star="Zac")
        self.history.add(changed, None)
        changed.lineup_a = changed.lineup_a[:1]
        self.history.add(changed, None)
        pool = self.history.snapshot()["pools"]["c"]
        self.assertEqual(len(pool), 5)
        self.assertEqual(pool[1], {"Vi": 8, "Zac": 1})
        self.assertEqual(self.data["pools"]["a"][1], {"Vi": 8})

    def test_snapshot_excludes_same_day_and_unfinished_series(self):
        grouped = [[fixture("01")], [fixture("02", star="Zac"), fixture("04", star="Zac")],
                   [fixture("03", star="Zac")], [fixture("03", star="Zac")]]
        _, data = next(snapshots(grouped, {}, [[{"series": 3}]]))
        self.assertEqual(data["pools"]["a"][1], {"Vi": 1})

    def test_forecast_uses_live_legal_pool(self):
        self.state["config"]["disabled"] = ["Gnar"]
        self.state["games"] = [{"actions": [{"id": "Viego", "kind": "pick"}]}]
        forecast = []
        rotation_lines(self.state, self.catalog, self.empty, self.empty, {}, [],
                       responses=self.data, forecast=forecast)
        self.assertEqual(len(forecast), 3)
        self.assertFalse({"Gnar", "Viego"}.intersection(forecast))

    def test_active_mode_and_fallback(self):
        state = validate(self.state, self.catalog)
        self.assertTrue(state["config"]["responses"])
        for roles in ({"responses": self.data}, {}):
            _, cards, _ = score_options(state, self.catalog, self.empty, self.empty,
                                        schedule("blue")[0], None, None, {}, roles)
            self.assertEqual("responseEvidence" in cards[0], bool(roles))
            self.assertEqual(bool(cards[0].get("rotationMoves")), bool(roles))

    def test_database_mismatch_rejects_artifact(self):
        database, path = self.root / "database", self.root / "artifact"
        database.write_bytes(b"one")
        path.write_text(json.dumps(dict(self.data, version=VERSION, database=grid_database_signature(database))))
        self.assertIsNotNone(load_responses(path, database))
        database.write_bytes(b"two")
        self.assertIsNone(load_responses(path, database))

    def test_sequence_mode_does_not_mutate_shared_pools(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "missing.db")
        app.responses = self.data
        with patch("draft_room.web.server.analyze", return_value={}) as analyze, \
                patch("draft_room.web.server.report", return_value=""):
            for use_players in (False, True):
                self.state["config"]["playerPools"] = use_players
                app.full_state(validate(self.state, self.catalog))
                model = analyze.call_args.args[6]["responses"]
                self.assertEqual(bool(model["pools"]), use_players)
                self.assertEqual(model["slots"], self.data["slots"])

    def test_profile_and_meta_windows_are_bounded(self):
        moves = [dict(t, id=str(i)) for i, t in enumerate(schedule("blue"))]
        for i in range(165):
            self.history.add(fixture(str(i), star="Zac"), moves)
        data = self.history.snapshot()
        self.assertEqual(data["pools"]["a"][1], {"Zac": 45})
        self.assertEqual(data["slots"][0], {"0": 160})
        self.assertEqual(data["transitions"]["1|Gnar"]["Ornn"], 8)

    def test_new_default_and_saved_ranking_choices(self):
        self.assertTrue(default_state()["config"]["hybrid"])
        self.assertTrue(validate({}, self.catalog)["config"]["hybrid"])
        for config in ({"rotation": False}, {"rotation": True},
                       {"rotation": True, "responses": True, "playerPools": False},
                       {"rotation": True, "responses": True, "playerPools": True}):
            saved = validate({"config": config}, self.catalog)
            self.assertFalse(saved["config"]["hybrid"])
            self.assertEqual(saved, validate(saved, self.catalog))

    def test_hybrid_uses_actor_side_for_both_kinds_and_selection_orders(self):
        for first in ("red", "blue"):
            self.state["config"]["first"] = first
            for allied in ("red", "blue"):
                self.state["config"]["side"] = allied
                hybrid = Demand({**self.data, "poolSide": allied}, self.state)
                history = Demand(self.data, self.state)
                sequence = Demand({**self.data, "pools": {}}, self.state)
                for i, turn in enumerate(schedule(first)):
                    side = int(turn["side"] != allied)
                    expected = history if side == 0 else sequence
                    self.assertEqual(hybrid.scores(i, side, None), expected.scores(i, side, None))

    def test_coaching_scenarios_use_legal_projected_prefix_and_sample_counts(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "missing.db")
        app.responses = self.data
        self.state["config"].update(side="blue", first="blue", disabled=["Jinx"])
        sample = {**self.empty, "picks": Counter(Jinx=7, Gnar=4, Ornn=3, Vi=3, Sejuani=2),
                  "games": 8, "side": None}
        with patch("draft_room.analysis.coach.analytics_history", return_value=(sample, sample)):
            result = app.full_state(self.state)
            analysis = result["analysis"]
            prediction = analysis["prediction"]
            self.assertEqual(prediction["slot"], 2)
            self.assertEqual(len(prediction["before"]), 1)
            self.assertEqual(prediction["previous"], prediction["before"][0]["id"])
            for row in prediction["rows"]:
                self.assertNotIn(row["id"], {"Jinx", prediction["previous"]})
                self.assertEqual(row["slot"], [self.data["slots"][1].get(row["id"], 0), 8])
            self.assertEqual(result["playerPools"]["team"][1]["counts"], {"Vi": 8})
            self.assertEqual(analysis["livePlans"], [{"locks": 0}, {"locks": 0}])
            for row in analysis["recommendations"]:
                self.assertEqual(row["branches"][0]["moves"][1:], row["rotationMoves"])
                self.assertGreater(len(row["branches"]), 1)
                for line in row["branches"]:
                    ids = [move["id"] for move in line["moves"]]
                    self.assertEqual(ids[0], row["id"])
                    self.assertNotIn("Jinx", ids)
                    self.assertEqual(len(set(ids)), len(ids))
                for alt in row["replacements"]:
                    self.assertNotIn(alt["id"], {"Jinx", row["id"]})
                    self.assertEqual(alt["role"], row["banRole"])
            self.assertEqual(self.state["actions"], [])
            self.state["actions"] = [dict(move, id=cid) for move, cid in zip(schedule("blue"),
                ["Gnar", "Ornn", "Sejuani", "Rakan", "Ivern", "Braum", "Vi", "Ashe", "Rell", "Ahri"])]
            analysis = app.full_state(self.state)["analysis"]
            self.assertEqual([p["locks"] for p in analysis["livePlans"]], [2, 2])
            self.assertIn("Vi", analysis["livePlans"][0]["plan"])

    def test_hybrid_mirrored_cards_and_forecast(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "missing.db")
        app.responses = self.data
        self.state["config"].update(side="red", contextual=False)
        sample = {**self.empty, "games": 8, "side": None}
        with patch("draft_room.analysis.coach.analytics_history", return_value=(sample, sample)):
            analysis = app.full_state(self.state)["analysis"]
            self.assertTrue(analysis["responseModel"])
            for key, enabled in (("recommendations", True), ("opponentRecommendations", False)):
                self.assertEqual(analysis[key][0]["responseEvidence"]["usePools"], enabled)
            self.state["config"].update(hybrid=False, playerPools=False)
            sequence = app.full_state(self.state)["analysis"]
            self.assertTrue(analysis["forecast"])
            self.assertEqual(analysis["forecast"], sequence["forecast"])
            self.assertNotIn("poolSide", self.data)

    def test_hybrid_fallback_is_original_on_both_sides(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "missing.db")
        for source, data in (("demo", self.data), ("grid", None), ("grid", self.data)):
            app.responses = data
            state = default_state()
            state["config"].update(source=source, first=other(state["config"]["side"]))
            fallback = app.full_state(state)
            self.assertTrue(fallback["state"]["config"]["hybrid"])
            self.assertFalse(fallback["analysis"]["responseModel"])
            state["config"].update(rotation=False, responses=False, hybrid=False)
            original = app.full_state(state)
            for key in ("recommendations", "opponentRecommendations", "forecast"):
                self.assertEqual(fallback["analysis"][key], original["analysis"][key])
