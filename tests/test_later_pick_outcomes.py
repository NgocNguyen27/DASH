import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from draft_room.backtests.later_pick_outcomes import DENIAL, NET, later_values
from draft_room.domain.state import schedule
from draft_room.grid.scouting import ordered_pair
from draft_room.web.server import App


class LaterPickOutcomeTest(unittest.TestCase):
    def test_feature_is_team_a_minus_team_b_for_recorded_picks(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog = App("http://127.0.0.1:8765", True, Path(temp), Path(temp) / "grid.sqlite3").catalog
        picks = {"blue": ["Rumble", "Vi", "Ahri", "Jinx", "Thresh"], "red": ["Gnar", "Sejuani", "Azir", "Kaisa", "Rell"]}
        bans = iter(["Aatrox", "Ashe", "Braum", "Corki", "Diana", "Elise", "Ezreal", "Fiora", "Galio", "Gragas"])
        queued = {side: iter(champions) for side, champions in picks.items()}
        actions = [{**turn, "id": next(queued[turn["side"]]) if turn["kind"] == "pick" else next(bans)}
                   for turn in schedule("blue")]
        game = SimpleNamespace(a="Cloud9 Kia", b="FlyQuest", side_a="blue", side_b="red", patch="16.1",
                               day="2026-01-10")
        gold = 600 * 20 if "Rumble" < "Gnar" else -600 * 20
        history = SimpleNamespace(scouting={"totals": {}, "picks": {}, "versus": {},
                                            "lane": {f"Top|{ordered_pair('Rumble', 'Gnar')}": (gold, 20)}})
        sample = {"games": 0, "ban_games": 0, "picks": {}, "bans": {}}
        roles = {"archive": {cid: {role: 20} for cid, role in zip(picks["blue"] + picks["red"],
                                                                  ["Top", "Jungle", "Mid", "Bot", "Support"] * 2)}}

        def chances(state, *_):
            later_red = {move["id"] for move in actions[len(state["actions"]) + 1:] if move["side"] == "red"}
            return {"Gnar": .5} if "Gnar" in later_red else {}

        with patch("draft_room.backtests.later_pick_outcomes.opponent_pick_chances", side_effect=chances):
            values = later_values(game, (1, "blue", False, actions), [], history,
                                  {"blue": (sample, sample), "red": (sample, sample)}, catalog=catalog, roles=roles)
        self.assertAlmostEqual(values[DENIAL], .5)
        self.assertAlmostEqual(values[NET], .5)


if __name__ == "__main__":
    unittest.main()
