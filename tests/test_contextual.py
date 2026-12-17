import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from draft_room.analysis.advisory import composition_change, draft_patterns, flexibility, pool_pressure
from draft_room.analysis.contextual import open_roles
from draft_room.analysis.responses import ResponseHistory
from draft_room.analysis.rotation import rotation_lines
from draft_room.backtests.context_report import compare
from draft_room.backtests.responses import align_prior_sides
from draft_room.domain.champions import Catalog
from draft_room.domain.state import default_state, schedule, validate
from draft_room.web.server import App
from tests.test_responses import fixture


class ContextTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.catalog = Catalog(self.root / "champions.json")
        self.state = default_state()
        self.state["config"].update(team="A", opponent="B", first="red", side="blue",
                                    source="grid", contextual=True, banImpact=True)
        self.sample = dict(games=12, ban_games=12, side=None, picks=Counter(Ornn=4, Ahri=8, Gnar=6),
                           bans=Counter(Azir=6))
        ids = "Gnar Ornn Sejuani Rakan Ivern Braum Vi Jinx Rell Lulu Ashe Viego Gwen Aatrox Gragas Poppy Azir Ahri Renekton Jax"
        moves = [dict(turn, id=cid) for turn, cid in zip(schedule("red"), ids.split())]
        self.state["actions"] = moves[:12]
        history = ResponseHistory()
        for i in range(10):
            game = fixture(str(i))
            game.side_a = "blue"
            history.add(game, moves)
        self.data = history.snapshot()

    def test_context_has_selection_order_and_no_future_updates(self):
        self.assertEqual(self.data["context"][0][0], ["b", "a"])
        self.assertEqual(len(self.data["context"]), 10)
        self.assertTrue(default_state()["config"]["contextual"])
        self.assertTrue(validate(self.state, self.catalog)["config"]["banImpact"])
        self.state["config"]["contextual"] = False
        self.assertFalse(validate(self.state, self.catalog)["config"]["banImpact"])

    def test_prior_bans_follow_the_team_across_side_and_archive_order_changes(self):
        a, b = fixture("01"), fixture("02")
        a.side_a, a.side_b = "blue", "red"
        b.a, b.b = "b", "a"
        b.side_a, b.side_b = "blue", "red"
        self.state["games"] = [{"side": "blue"}, {"side": "blue"}]
        align_prior_sides(self.state, [a, b])
        self.assertEqual([g["side"] for g in self.state["games"]], ["blue", "red"])

    def test_flex_role_mass(self):
        class Flex:
            def plans(self, picks):
                return [{"X": "Top"}, {"X": "Mid"}]

            def roles(self, cid):
                return {"Top": 3, "Mid": 1}

        chances = open_roles(Flex(), ["X"])
        self.assertEqual((chances["Top"], chances["Mid"], chances["Bot"]), (.25, .75, 1))

    def test_pattern_counts_use_prior_team_side_and_visible_locks(self):
        self.state["games"] = [{"side": "red", "actions": [
            {"side": s, "kind": "ban", "id": cid} for s, cid in (("red","Gwen"), ("blue","Shen"))]}]
        data = dict(draft_patterns(self.state, schedule("red"), self.data, ["Gwen", "Shen"]))
        self.assertEqual(data, {"Gwen": {"team": [10,10], "sequence": [10,10],
                                         "overlap": [10,10], "last": ["Ashe","Viego"], "earlierBans": 1}})
        self.state["actions"][-1]["id"] = "Nami"
        data = dict(draft_patterns(self.state, schedule("red"), self.data, ["Gwen"]))
        self.assertNotIn("sequence", data["Gwen"])
        self.assertEqual(data["Gwen"]["overlap"], [10,10])

    def test_advisory_bans_preserve_entire_search(self):
        args = (self.state, self.catalog, self.sample, self.sample, {}, ["Aatrox", "Gragas", "Gwen"])
        model = {**self.data, "contextual": True, "poolSide": "blue"}
        baseline = rotation_lines(*args, responses=model, strategic=True, explore=True)
        current = rotation_lines(*args, responses=model, strategic=True, explore=True, advisory=True)
        evidence = {cid: line.pop("advisory") for cid,line in current.items()}
        self.assertEqual(baseline, current)
        self.assertIn("history", evidence["Gwen"])
        ban = evidence["Gwen"]["ban"]
        self.assertNotIn("points", ban)
        self.assertNotIn("Gwen", (ban["banReply"], ban["replacement"]))

    def test_pressure_excludes_unavailable_and_wrong_role(self):
        class Planner:
            def plans(self, picks):
                return [{picks[-1]: "Bot" if picks[-1] == "Jinx" else "Mid"}]

        profiles = [[(c, None) for c in ("Azir", "Azir", "Ahri", "Jinx", "Orianna", "Ahri")]]
        record = {"index": 0, "role": "Mid"}
        info = pool_pressure("Azir", record, profiles, Planner(), (), {"Azir", "Jinx", "Ahri"})
        self.assertEqual(info["games"], 2)
        self.assertEqual(info["alternatives"], [("Ahri", 2)])
        self.assertEqual(info["remaining"], 1)

    def test_flex_counts_survivors_and_immediate_composition_only(self):
        before = [{"Karma": "Mid"}, {"Karma": "Support"}]
        after = [{"Karma": "Support", "Tristana": r} for r in ("Bot", "Mid")]
        flex = flexibility(before, after, ["Karma"], "Tristana")
        self.assertEqual((flex["before"], flex["after"], flex["surviving"]), (2,2,1))
        self.assertEqual(flex["narrowed"], {"Karma": ["Support"]})
        change = composition_change(("Jinx", "Lulu", "Ornn"), (), {}, {}, {}, self.catalog)
        self.assertEqual(change["plan"], "Protect the carry")
        self.assertEqual(change["tools"]["Frontline"], 0)
        self.assertIn("previous", change)

    def test_second_bans_leave_forecast_and_stage_one_paths_intact(self):
        self.state["config"]["disabled"] = ["Gwen"]
        ids = ["Aatrox", "Gragas", "Jax", "Renekton", "Gwen"]
        def run(enabled):
            guesses = []
            lines = rotation_lines(self.state, self.catalog, self.sample, self.sample, {}, ids,
                                   responses={**self.data, "contextual": True, "banImpact": enabled,
                                              "poolSide": "blue"}, forecast=guesses)
            return lines, guesses

        before, forecast = run(False)
        after, current = run(True)
        self.assertEqual(current, forecast)
        self.assertNotIn("Gwen", current)
        self.assertNotIn("Gwen", after)
        self.assertEqual(set(before), set(after))
        self.assertTrue(any("banScenario" in line for line in after.values()))
        for cid, line in after.items():
            self.assertEqual(line["moves"], before[cid]["moves"])
            if "banScenario" in line:
                result = line["banScenario"]
                self.assertAlmostEqual(line["points"], before[cid]["points"] + result["points"])
                self.assertNotIn(cid, [result["banReply"], result["replacement"]])
                self.assertNotEqual(result["replacement"], result["banReply"])
                self.assertNotIn("Gwen", result.values())

    def test_impact_covers_feasible_bans_outside_top_24_picks(self):
        self.state["actions"] = []
        self.state["config"]["first"] = "blue"
        model = {**self.data, "contextual": True, "banImpact": True, "poolSide": "blue"}
        # Use low-demand roots alongside the most frequent picks.
        ids = ["Gnar", "Azir", "Vi", "Yorick", "Zilean", "Bard", "Singed", "Shaco"]
        lines = rotation_lines(self.state, self.catalog, self.sample, self.sample, {}, ids, responses=model)
        self.assertEqual(set(lines), set(ids))
        for cid, row in lines.items():
            self.assertIn("banScenario", row, cid)
            self.assertNotIn(cid, (row["banScenario"]["replacement"], row["banScenario"]["banReply"]))

    def test_live_scoring_uses_same_ban_adjustment_and_safe_fallback(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "missing.db")
        app.responses = self.data
        with patch("draft_room.analysis.coach.analytics_history", return_value=(self.sample, self.sample)):
            live = app.full_state(self.state)["analysis"]
            self.assertTrue(any("banScenario" in r for r in live["recommendations"]))
            app.responses = None
            fallback = app.full_state(self.state)["analysis"]
            self.assertFalse(fallback["responseModel"])
            self.assertFalse(any("banScenario" in r for r in fallback["recommendations"]))
            self.assertNotIn("contextual", self.data)

    def test_shortlist_misses_count_as_lost_or_gained(self):
        result = compare([({"series": i},) for i in range(3)], [0, 3, 5], [2, 0, 1])
        self.assertEqual((result["gained"], result["lost"]), (2, 1))
