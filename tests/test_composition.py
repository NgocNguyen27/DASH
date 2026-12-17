from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from draft_room.analysis.composition import edge, evaluate
from draft_room.analysis.execution import game_plan
from draft_room.analysis.macro_strategy import analyze_macro
from draft_room.analysis.rotation import rotation_lines
from draft_room.domain.champions import Catalog, ROLES
from draft_room.domain.state import default_state, schedule, validate


PROTECT = ("Ornn", "Sejuani", "Viktor", "Jinx", "Lulu")
DIVE = ("Camille", "Vi", "Galio", "Kaisa", "Rell")


class CompositionTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.catalog = Catalog(Path(folder.name) / "champions.json")

    def test_matchup_symmetry_and_order(self):
        self.assertAlmostEqual(edge(PROTECT, DIVE), -edge(DIVE, PROTECT))
        self.assertEqual(edge(PROTECT, DIVE), edge(PROTECT[::-1], DIVE[::-1]))
        self.assertEqual(edge(PROTECT, ()), 0.)

    def test_follow_up_requires_another_champion(self):
        self.assertNotIn("follow", evaluate(frozenset(["Vi"]), frozenset()).strengths)
        self.assertIn("follow", evaluate(frozenset(["Vi", "Orianna"]), frozenset()).strengths)

    def test_opponent_peel_and_dive_change_execution(self):
        dive = frozenset(DIVE)
        defended = evaluate(dive, frozenset(PROTECT))
        self.assertIn("disengage", defended.risks)
        self.assertLess(defended.value, evaluate(dive, frozenset()).value)
        exposed = evaluate(frozenset(["Jinx", "Viktor", "Jayce"]), dive)
        self.assertIn("exposed", exposed.risks)
        self.assertIn("antiDive", evaluate(frozenset(PROTECT), dive).strengths)

    def test_locked_plan_explains_counter_and_fallback_even_without_history(self):
        roles = [dict(zip(team, ROLES)) for team in (PROTECT, DIVE)]
        result = analyze_macro(None, PROTECT, DIVE, *roles, self.catalog, "demo")
        plan = result["composition"]
        self.assertEqual(plan["title"], "Protect the carry")
        self.assertIn("Lulu (support)", plan["plan"])
        self.assertIn("Jinx", plan["plan"])
        self.assertEqual(plan["enemyTitle"], "Coordinated dive")
        self.assertIn("flank", plan["watch"])
        self.assertIn("protection", plan["fallback"])
        reverse = game_plan(DIVE, PROTECT, *roles[::-1], self.catalog)
        self.assertEqual(reverse["execution"], "High")
        self.assertTrue(reverse["risks"])

    def test_farm_conflict_and_alternate_paths(self):
        farm = frozenset(["Gwen", "Graves", "Azir", "Jinx", "Lulu"])
        self.assertIn("economy", evaluate(farm, frozenset()).risks)
        for champs, expected in ((["Fiora", "Sivir"], "Side-lane pressure"),
                                 (["Jayce", "Ziggs", "Poppy"], "Siege and zone"),
                                 (["Ornn", "Lucian"], "Front to back"),
                                 (["Nautilus", "Jhin"], "Catch and convert")):
            self.assertEqual(evaluate(frozenset(champs), frozenset()).plan, expected)

    def test_last_pick_can_fix_exposure_and_does_not_change_forecast(self):
        state = default_state()
        state["config"].update(side="red", source="grid", executionRanking=True)
        teams = {"blue": iter(DIVE), "red": iter(["Jayce", "Graves", "Viktor", "Jinx"])}
        order = schedule("blue")
        state["actions"] = [dict(turn, id=next(teams[turn["side"]]) if turn["kind"] == "pick" else None)
                            for turn in order[:-1]]
        state = validate(state, self.catalog)
        self.assertTrue(state["config"]["executionRanking"])
        model = {"games": 1, "slots": [{} for _ in order], "phases": {}, "patches": {},
                 "pools": {}, "transitions": {}, "poolSide": "red"}
        sample = {"picks": Counter(), "bans": Counter(), "games": 0}
        forecasts = []
        for enabled in (False, True):
            guesses = []
            lines = rotation_lines(state, self.catalog, sample, sample, {}, ["Lulu", "Zyra"],
                                   responses=model, forecast=guesses, composition=enabled)
            forecasts.append(guesses)
            if enabled:
                self.assertGreater(lines["Lulu"]["compositionPoints"], lines["Zyra"]["compositionPoints"])
                self.assertTrue(all(abs(row["compositionPoints"]) <= .18 for row in lines.values()))
                self.assertEqual(lines["Lulu"]["moves"], [])
            else:
                self.assertNotIn("compositionPoints", lines["Lulu"])
        self.assertEqual(forecasts[0], forecasts[1])
