import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zstandard import ZstdCompressor

from draft_room.analysis.macro_strategy import analyze_macro, comparable_drafts, reconcile
from draft_room.domain.champions import Catalog, ROLES
from draft_room.domain.state import default_state, next_move, transition, validate
from draft_room.grid.macro_scouting import OUTER_TURRETS, observations, read_feed
from draft_room.web.server import App


OURS = ("Ornn", "Vi", "Orianna", "Jinx", "Lulu")
ENEMY = ("Gnar", "Sejuani", "Viktor", "Aphelios", "Thresh")


def historic(game, picks, win, **metrics):
    return {"game": game, "day": "2026-10-03", "patch": "16.19", "team": "Example team", "opponent": "Rival team",
            "picks": picks, "roles": dict(zip(ROLES, picks)), "win": win, "metrics": metrics}


class MacroStrategyTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root / "champions.json")

    def test_reads_kill_positions_from_snapshots_and_requires_standing_turrets(self):
        lineup = {role: ("b" + role, champ) for role, champ in zip(ROLES, OURS)}
        enemy = {role: ("r" + role, champ) for role, champ in zip(ROLES, ENEMY)}
        players = {pid: side for roles, side in ((lineup, "blue"), (enemy, "red")) for pid, _ in roles.values()}
        tower_positions = {key: {"x": 3900, "y": 3900} for key in OUTER_TURRETS}
        tower_positions.update({"red-turret-bot-1": {"x": 13866, "y": 4505},
                                "blue-turret-bot-1": {"x": 10504, "y": 1029}})
        towers = [{"id": key, "position": xy} for key, xy in tower_positions.items()]
        team_gold = [{"players": [{"id": pid, "totalMoneyEarned": 4700 if side == "blue" else 4000}
                                  for pid, _ in roles.values()]}
                     for roles, side in ((lineup, "blue"), (enemy, "red"))]

        def event(kind, second, **parts):
            game = {"id": "g", "clock": {"currentSeconds": second}, **parts.pop("game", {})}
            return {"type": kind, "seriesState": {"games": [game]}, **parts}

        def fighter(pid, x, y):
            return {"id": pid, "stateDelta": {"game": {"kills": 1}},
                    "state": {"game": {"position": {"x": x, "y": y}}}}

        events = [{"type": "grid-started-feed"},
                  event("series-started-game", 0, game={"structures": towers}, target={"id": "g"}),
                  event("player-completed-slayDragon", 340, actor={"id": "bJungle"}),
                  event("player-killed-player", 480, actor=fighter("bJungle", 13740, 4300),
                        target=fighter("rBot", 13910, 4350)),
                  event("player-destroyed-tower", 500, target={"id": "blue-turret-bot-1"}),
                  event("player-killed-player", 520, actor=fighter("rJungle", 10700, 1200),
                        target=fighter("bBot", 10580, 1300)),
                  event("player-completed-slayDragon", 660, actor={"id": "rJungle"}),
                  event("player-purchased-item", 885, game={"teams": team_gold}),
                  event("series-ended-game", 1500, target={"id": "g"})]
        feed = self.root / "macro.zst"
        feed.write_bytes(ZstdCompressor().compress(
            "\n".join(json.dumps({"events": [row]}) for row in events).encode()))
        record = read_feed(feed, {("1", "g"): (players, {"blue": "bJungle", "red": "rJungle"})})[("1", "g")]
        macro = observations(record, "blue", "red", lineup, enemy)
        self.assertTrue(macro["firstDrake"])
        self.assertEqual(macro["firstDrakeAt"], 340)
        self.assertTrue(macro["botJungleKill"])
        self.assertTrue(macro["botDeath"])
        self.assertEqual(macro["towerKillAt"], 480)
        self.assertFalse(macro["towerDeath"])
        self.assertEqual(macro["topGold"], 1400)
        self.assertEqual(macro["botGold"], 1400)

    def test_matches_same_role_archetypes_and_reports_wins_losses_and_opponent(self):
        swapped = ("Ornn", "Vi", "Azir", "Jinx", "Lulu")
        incompatible = ("Ornn", "Vi", "Zed", "Jinx", "Lulu")
        examples = [historic("win" + str(i), swapped if i == 0 else OURS, True,
                             firstDrake=True, topGold=100) for i in range(3)]
        examples += [historic("loss" + str(i), OURS, False, firstDrake=False, topGold=-1200)
                     for i in range(3)]
        examples += [historic("opponent" + str(i), ENEMY, True, towerKill=True) for i in range(3)]
        examples.append(historic("exclude", incompatible, True, firstDrake=True))
        plans = [{cid: role for role, cid in zip(ROLES, champs)} for champs in (OURS, ENEMY)]
        result = analyze_macro(examples, OURS, ENEMY, *plans, self.catalog, "grid")
        self.assertEqual(result["ours"], {"matches": 6, "wins": 3, "exact": 5, "oneSwap": 1, "twoSwaps": 0,
                                          "span": "2026-10 · 1 patch"})
        self.assertEqual(result["wins"][0]["evidence"], "3/3 wins · 0/3 losses")
        self.assertTrue(any(card["title"] == "Cover top before the deficit grows" for card in result["losses"]))
        self.assertEqual(result["warnings"][0]["title"], "Watch for an early dive")
        self.assertEqual(result["warnings"][0]["evidence"], "3/3 opponent wins")

    def test_two_swaps_keep_a_core_and_skip_older_seasons(self):
        rows = [historic("current", OURS, True),
                {**historic("previous", OURS, True), "patch": "15.8", "day": "2025-05-01"},
                {**historic("old", OURS, True), "patch": "14.8", "day": "2024-05-01"},
                historic("core-intact", ("Ornn", "Sejuani", "Azir", "Jinx", "Lulu"), True),
                historic("cores-changed", ("Ornn", "Vi", "Azir", "Jinx", "Nami"), True)]
        plan = dict(zip(OURS, ROLES))
        found = comparable_drafts(rows, OURS, plan, self.catalog)
        self.assertEqual({row["game"]: len(swaps) for row, swaps in found},
                         {"current": 0, "previous": 0, "core-intact": 2})

    def test_reference_cards_flag_conflicting_direct_lane_evidence(self):
        patterns = {"lanes": [
            {"lane": "Bot", "label": "Bot duo", "verdict": "disadvantage", "planEligible": True, "games": 8},
            {"lane": "Top", "label": "Top lane", "verdict": "advantage", "planEligible": True, "games": 12}]}
        wins = [{"metric": "botGold"}, {"metric": "topGold"}, {"metric": "firstDrake"}]
        losses = [{"metric": "topGold"}, {"metric": "botDeath"}]
        reconcile(patterns, wins, losses)
        self.assertIn("8 direct games", wins[0]["conflict"])
        self.assertIn("12 direct games", losses[0]["conflict"])
        self.assertTrue(all("conflict" not in card for card in wins[1:] + losses[1:]))

    def test_finished_series_game_plan_uses_the_final_games_side(self):
        app = App("http://127.0.0.1:1", offline=True, runtime=self.root, grid_path=self.root / "grid.sqlite3")
        state = default_state()
        state["config"].update(format=1, side="red")
        picks = {"blue": iter(ENEMY), "red": iter(OURS)}
        while slot := next_move(state):
            cid = next(picks[slot["side"]]) if slot["kind"] == "pick" else None
            transition(state, {"type": "apply", "id": cid}, app.catalog)
        transition(state, {"type": "finish", "winner": "us"}, app.catalog)
        state["config"]["side"] = "blue"
        with patch("draft_room.analysis.coach.analyze_macro") as macro:
            macro.return_value = None
            app.full_state(state)
        macro.assert_called_once()
        self.assertEqual(macro.call_args.args[-1], "red")

    def test_game_plan_appears_for_ten_locks_and_uses_grid(self):
        app = App("http://127.0.0.1:8765", True, self.root, self.root / "grid.sqlite3")
        app.macro_scouting = [historic("archived", OURS, True, firstDrake=True, firstDrakeAt=407)]
        state = default_state()
        state["config"].update(source="grid", format=1)
        picks = {"blue": iter(OURS), "red": iter(ENEMY)}
        self.assertIsNone(app.full_state(state)["analysis"]["macroStrategy"])
        while slot := next_move(state):
            cid = next(picks[slot["side"]]) if slot["kind"] == "pick" else None
            transition(state, {"type": "apply", "id": cid}, app.catalog)
        final = app.full_state(state)["analysis"]["macroStrategy"]
        self.assertEqual(final["source"], "grid")
        self.assertEqual(final["wins"][0]["example"]["game"], "archived")
        self.assertFalse(final["wins"][0]["repeated"])
        # GRID is the only scouting source: series saved with the retired demo source load as GRID.
        migrated = validate({**state, "config": {**state["config"], "source": "demo"}}, app.catalog)
        self.assertEqual(migrated["config"]["source"], "grid")
        transition(state, {"type": "undo"}, app.catalog)
        self.assertIsNone(app.full_state(state)["analysis"]["macroStrategy"])
