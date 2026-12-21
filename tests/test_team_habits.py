import unittest

from draft_room.analysis.responses import HABIT_HALF_LIFE, HABIT_SHRINK, Demand, ResponseHistory, habit_counts
from draft_room.domain.state import default_state, schedule
from tests.test_responses import fixture

IDS = ["Gnar", "Ornn", "Sejuani", "Rakan", "Ivern", "Braum", "Vi", "Jinx", "Rell", "Lulu", "Ashe", "Viego",
       "Gwen", "Aatrox", "Gragas", "Poppy", "Azir", "Ahri", "Renekton", "Jax"]


class TeamHabitTests(unittest.TestCase):
    """The forecast's team habits: each team's own recent picks and bans, per phase."""

    def history(self, drafts=4):
        history = ResponseHistory()
        order = schedule("blue")
        for i in range(drafts):
            game = fixture(str(i))
            game.side_a = "blue"
            history.add(game, [dict(move, id=cid) for move, cid in zip(order, IDS)])
        return history.snapshot()

    def test_each_team_keeps_only_its_own_moves(self):
        habits = self.history()["habits"]
        # Team "a" drafted first on blue: first ban Gnar, first pick Vi. Team "b" banned Ornn and picked Jinx.
        self.assertIn("Gnar", habits["a"]["phases"]["1"])
        self.assertNotIn("Ornn", habits["a"]["phases"]["1"])
        self.assertIn("Vi", habits["a"]["phases"]["2"])
        self.assertIn("Ornn", habits["b"]["phases"]["1"])
        self.assertIn("Jinx", habits["b"]["phases"]["2"])
        self.assertEqual(habits["a"]["drafts"], 4)

    def test_recent_drafts_weigh_more(self):
        counts = habit_counts([[(1, "Old")]] + [[(1, "New")]] * HABIT_HALF_LIFE)
        self.assertAlmostEqual(counts["phases"]["1"]["Old"], .5, places=3)
        self.assertGreater(counts["phases"]["1"]["New"], counts["phases"]["1"]["Old"])

    def demand(self, data, **extra):
        state = default_state()
        state["config"].update(team="a", opponent="b", first="blue", side="blue")
        return Demand({**data, **extra}, state)

    def test_team_habits_add_to_the_league_prior(self):
        data = self.history(drafts=6)
        league = self.demand(data, teamFirst=False)
        team = self.demand(data)
        self.assertEqual(team.trust[0], 6 / (6 + HABIT_SHRINK))
        self.assertEqual(league.trust, [0., 0.])
        # Slot 0 is team a's first ban: its own ban habit (Gnar) gains. Counting only a's own bans, team b's
        # pick Azir keeps exactly its league score.
        base_league, _ = league.scores(0, 0, None)
        base_team, _ = team.scores(0, 0, None)
        self.assertGreater(base_team["Gnar"], base_league["Gnar"])
        own_bans, _ = self.demand(data, banHabit="own").scores(0, 0, None)
        self.assertAlmostEqual(own_bans.get("Azir", 0), base_league.get("Azir", 0))

    def test_a_ban_also_weighs_what_the_other_team_picks(self):
        data = self.history(drafts=6)
        own = self.demand(data, banHabit="own").scores(0, 0, None)[0]
        both = self.demand(data).scores(0, 0, None)[0]
        # Jinx is team b's pick: only the blended ban forecast credits banning it.
        self.assertGreater(both.get("Jinx", 0), own.get("Jinx", 0))
        self.assertLess(both["Gnar"], own["Gnar"])


if __name__ == "__main__":
    unittest.main()
