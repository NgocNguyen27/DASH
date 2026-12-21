import tempfile
import unittest
from pathlib import Path

from draft_room.analysis import preference
from draft_room.analysis.coach import keep_builders, plan_cards
from draft_room.analysis.coaching import opponent_view
from draft_room.domain.state import ACTIONS, COMPOSITION_PLANS, default_state, transition, validate
from draft_room.web.server import App
from draft_room.analysis.opinion import build_opinion
from tests.test_opinion import FakeCatalog, FakePlans


class PlanNeedsTests(unittest.TestCase):
    def test_every_plan_lists_its_pieces(self):
        self.assertEqual(set(preference.NEEDS), set(COMPOSITION_PLANS))

    def test_a_pick_earns_points_for_the_pieces_it_fills(self):
        # Vi starts fights and dives; Wukong is the second diver.
        self.assertEqual(preference.open_needs("Coordinated dive", {"Vi"}), ["a second diver"])
        self.assertEqual(preference.filled("Coordinated dive", {"Vi"}, "Wukong"), ["a second diver"])
        self.assertEqual(preference.filled("Coordinated dive", {"Vi"}, "Jinx"), [])
        two = preference.filled("Protect the carry", {"Jinx"}, "Braum")
        self.assertEqual(two, ["a protector for the carry", "frontline or a second protector"])
        plan = "Protect the carry"
        self.assertEqual(preference.points(plan, []), 0.0)
        self.assertEqual(preference.points(plan, two[:1]), preference.FIRST)
        self.assertEqual(preference.points(plan, two), preference.FIRST + preference.FURTHER)
        self.assertEqual(preference.points(plan, ["a", "b", "c", "a scaling carry"]), preference.CAP)
        # A broad supporting piece alone earns less than a core piece.
        self.assertEqual(preference.points(plan, ["frontline or a second protector"]), preference.SUPPORTING)
        self.assertEqual(preference.needs_by_weight("Siege and zone", set()),
                         ["a poke champion", "a second poke champion", "frontline, peel or wave clear"])

    def test_a_carry_cannot_protect_itself(self):
        self.assertEqual(preference.open_needs("Protect the carry", {"Jinx"})[0], "a protector for the carry")
        self.assertNotIn("a protector for the carry", preference.open_needs("Protect the carry", {"Jinx", "Lulu"}))

    def test_status_and_off_plan(self):
        status = preference.status("Coordinated dive", {"Vi"})
        self.assertEqual([need["met"] for need in status["needs"]], [True, True, False])
        self.assertEqual((status["complete"], status["picksLeft"], status["reachable"]), (False, 4, True))
        self.assertIsNone(preference.status("", {"Vi"}))
        # With one pick left after a non-diver, two dive pieces cannot both be added.
        team = {"Ezreal", "Lulu", "Ornn"}
        self.assertIn("with 1 pick left", preference.off_plan("Coordinated dive", team, "Jinx"))
        self.assertEqual(preference.off_plan("Coordinated dive", team, "Vi"), "")
        self.assertEqual(preference.off_plan("Coordinated dive", {"Ornn"}, "Jinx"), "")


class ThreatTests(unittest.TestCase):
    def test_every_plan_lists_the_champions_that_break_it(self):
        self.assertEqual(set(preference.THREATS), set(COMPOSITION_PLANS))
        self.assertEqual(preference.threats("Protect the carry", "Zed"),
                         ["a diver or assassin that reaches the carry"])
        # Vi dives and starts fights, so banning her covers both threats to the carry.
        self.assertEqual(len(preference.threats("Protect the carry", "Vi")), 2)
        self.assertEqual(preference.threats("Coordinated dive", "Janna"), ["peel or disengage that stops the dive"])
        self.assertEqual(preference.threats("Siege and zone", "Janna"), [])

    def test_a_ban_earns_points_for_each_threat_it_removes(self):
        self.assertEqual(preference.threat_points([]), 0.0)
        self.assertEqual(preference.threat_points(["a"]), preference.THREAT)
        self.assertEqual(preference.threat_points(["a", "b"]), preference.THREAT_CAP)
        self.assertEqual(preference.protects("Protect the carry", ["hard engage that locks down the carry"]),
                         "Clears the way for Protect the carry: removes hard engage that locks down the carry.")
        status = preference.status("Front to back", [])
        self.assertEqual(status["threats"], preference.threat_labels("Front to back"))


class StateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = App("http://127.0.0.1:8765", True, Path(temp.name), Path(temp.name) / "grid.sqlite3")
        self.catalog = self.app.catalog

    def test_the_preference_is_validated_and_lasts_one_game(self):
        state = default_state()
        with self.assertRaises(ValueError):
            transition(state, {"type": "settings", "config": {"preferredComposition": "Turtle"}}, self.catalog)
        state = transition(state, {"type": "settings", "config": {"preferredComposition": "Coordinated dive"}},
                           self.catalog)
        self.assertEqual(state["config"]["preferredComposition"], "Coordinated dive")
        self.assertEqual(validate(state, self.catalog)["config"]["preferredComposition"], "Coordinated dive")
        self.assertEqual(opponent_view(state)["config"]["preferredComposition"], "")
        available = iter(self.catalog.by_id)
        for _ in ACTIONS:
            transition(state, {"type": "apply", "id": next(available)}, self.catalog)
        state = transition(state, {"type": "finish", "winner": "us"}, self.catalog)
        self.assertEqual(state["config"]["preferredComposition"], "")

    def test_recommendations_lean_toward_the_preferred_plan(self):
        state = default_state()
        for _ in range(6):
            transition(state, {"type": "apply", "id": None}, self.catalog)
        plain = self.app.full_state(state)["analysis"]
        self.assertIsNone(plain["preference"])
        state["config"]["preferredComposition"] = "Siege and zone"
        steered = self.app.full_state(state)["analysis"]
        self.assertEqual(steered["preference"]["plan"], "Siege and zone")
        cards = [row for row in steered["recommendations"] if not row.get("optionalFlex")]
        builders = [row for row in cards if row.get("preferenceNeeds")]
        self.assertTrue(builders)
        for row in builders:
            self.assertGreater(row["preferencePoints"], 0)
            self.assertTrue(row["tagline"].startswith("Builds Siege and zone"))
            self.assertIn("Preferred plan", [line["label"] for line in row["read"]["strengths"]])
        # The preference adds its points on top of the engine's own score for the same champion.
        before = {row["id"]: row["rankScore"] for row in plain["recommendations"] if not row.get("optionalFlex")}
        shared = [row for row in builders if row["id"] in before]
        for row in shared:
            self.assertAlmostEqual(row["rankScore"], before[row["id"]] + row["preferencePoints"], places=3)


    def test_bans_lean_toward_removing_threats_to_the_plan(self):
        state = default_state()
        plain = self.app.full_state(state)["analysis"]
        state["config"]["preferredComposition"] = "Protect the carry"
        steered = self.app.full_state(state)["analysis"]
        cards = [row for row in steered["recommendations"] if not row.get("optionalFlex")]
        self.assertEqual(cards[0]["kind"], "ban")
        threats = [row for row in cards if row.get("preferenceNeeds")]
        self.assertTrue(threats)
        for row in threats:
            self.assertEqual(row["preferencePoints"], preference.threat_points(row["preferenceNeeds"]))
            self.assertTrue(row["tagline"].startswith("Clears the way for Protect the carry"))
            self.assertIn("Preferred plan", [line["label"] for line in row["read"]["strengths"]])
        before = {row["id"]: row["rankScore"] for row in plain["recommendations"] if not row.get("optionalFlex")}
        for row in threats:
            if row["id"] in before:
                self.assertAlmostEqual(row["rankScore"], before[row["id"]] + row["preferencePoints"], places=3)


class ShortlistTests(unittest.TestCase):
    def test_each_open_piece_gets_its_best_candidate_in_the_shortlist(self):
        needs = {3: ["a poke champion"], 4: ["a poke champion"], 5: ["frontline, peel or wave clear"], 1: ["x"]}
        rows = [{"id": str(i), "preferenceNeeds": needs.get(i, [])} for i in range(8)]
        size = keep_builders(rows, 2, rows, ["a poke champion", "a second poke champion",
                                             "frontline, peel or wave clear"])
        self.assertEqual([row["id"] for row in rows[:size]], ["0", "1", "3", "5"])
        self.assertEqual(len({row["id"] for row in rows}), 8)
        # Pieces already covered move nothing.
        self.assertEqual(keep_builders(rows, size, rows, ["a poke champion"]), size)

    def test_the_cards_show_the_best_plan_pick_and_the_engine_pick_without_it(self):
        def option(cid, score, plan=0.):
            return {"id": cid, "rankScore": score + plan, "preferencePoints": plan}
        # Without builders, the ranking decides alone.
        plain = [option("a", 3), option("b", 2), option("c", 1), option("d", .5)]
        self.assertEqual(plan_cards(plain), plain[:3])
        # Builders d and e outrank everything; a is still the engine's own best pick and keeps a card.
        options = [option("d", 1.5, 1.0), option("e", 1.2, 1.0), option("a", 2.0), option("b", 1.9)]
        options.sort(key=lambda row: -row["rankScore"])
        self.assertEqual([row["id"] for row in plan_cards(options)], ["d", "e", "a"])
        self.assertTrue(options[2]["offPlanBest"])
        # A low-ranked builder still gets the last card.
        late = [option("a", 3), option("b", 2.9), option("c", 2.8), option("d", .1, .2)]
        self.assertEqual([row["id"] for row in plan_cards(late)], ["a", "b", "d"])


class ReadTests(unittest.TestCase):
    def read(self, cid, ours, option=None):
        turn = {"kind": "pick", "side": "blue", "phase": 2}
        settings = {"team": "Cloud9 Kia", "opponent": "FlyQuest", "preferredComposition": "Coordinated dive"}
        sample = {"games": 0, "picks": {}}
        focused = {"option": option, "rank": 1, "considered": None} if option else None
        return build_opinion(cid, turn, focused, [option] if option else [], None, ours, [], FakePlans(),
                             FakePlans(), None, FakeCatalog(), settings, sample, sample, {})

    def test_the_read_names_what_the_pick_adds_or_costs(self):
        read = self.read("Wukong", ["Vi"])
        line = next(row for row in read["strengths"] if row["label"] == "Preferred plan")
        self.assertEqual(line["text"], "Builds Coordinated dive: adds a second diver.")
        late = self.read("Jinx", ["Ezreal", "Lulu", "Ornn"])
        self.assertIn("Off plan", [row["label"] for row in late["risks"]])

    def test_the_read_names_the_threat_a_ban_removes(self):
        settings = {"team": "Cloud9 Kia", "opponent": "FlyQuest", "preferredComposition": "Coordinated dive"}
        sample = {"games": 0, "picks": {}}
        read = build_opinion("Janna", {"kind": "ban", "side": "blue", "phase": 1}, None, [], None, [], [],
                             FakePlans(), FakePlans(), None, FakeCatalog(), settings, sample, sample, {})
        line = next(row for row in read["strengths"] if row["label"] == "Preferred plan")
        self.assertEqual(line["text"], "Clears the way for Coordinated dive: removes peel or disengage that stops the dive.")


if __name__ == "__main__":
    unittest.main()
