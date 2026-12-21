import tempfile
import unittest
from pathlib import Path

from draft_room.analysis.coach import CandidateSlate, rank_option, recommendation_reasons
from draft_room.analysis.fearless_strategy import evaluate_fearless, future_games
from draft_room.analysis.later_picks import later_pick_effects, later_pick_points
from draft_room.analysis.ranking_policy import LEGACY
from draft_room.analysis.recommend_evidence import Scouting, reason
from draft_room.domain.state import default_state
from draft_room.grid.scouting import ordered_pair
from draft_room.web.server import App


def oriented(cid, rival, wins, games):
    return wins if cid < rival else games - wins, games


class SeriesEffectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        self.catalog = App("http://127.0.0.1:8765", True, path, path / "grid.sqlite3").catalog
        self.config = {**default_state()["config"], "source": "grid"}

    def scouting(self, lane=None, versus=None):
        return Scouting({"totals": {}, "picks": {}, "lane": lane or {}, "versus": versus or {}},
                        self.config, self.catalog)

    def test_only_clear_counters_of_likely_picks_score(self):
        row = {"id": "Rumble", "kind": "pick", "primaryLane": "Top"}
        gold = 600 * 20 if "Rumble" < "Gnar" else -600 * 20
        scouting = self.scouting(
            lane={f"Top|{ordered_pair('Rumble', 'Gnar')}": (gold, 20)},
            versus={ordered_pair("Rumble", "Ahri"): (30, 30),
                    ordered_pair("Rumble", "Jayce"): oriented("Rumble", "Jayce", 5, 8),
                    ordered_pair("Rumble", "Camille"): oriented("Rumble", "Camille", 5, 30)})
        chances = {"Gnar": .6, "Rumble": .8, "Ahri": .9, "Jayce": .9, "Camille": .4}
        effects = later_pick_effects(row, chances, scouting, self.catalog, "FlyQuest")
        self.assertEqual([entry["champion"] for entry in effects], ["Gnar"])
        self.assertAlmostEqual(effects[0]["points"], .6)
        self.assertIn("60% of the projected drafts", effects[0]["detail"])
        self.assertIn("+600 Top gold", effects[0]["summary"])

        net = later_pick_effects(row, chances, scouting, self.catalog, "FlyQuest", net=True)
        self.assertEqual([entry["label"] for entry in net], ["Deny Gnar", "Exposed to Camille"])
        self.assertAlmostEqual(later_pick_points(net), .2)
        self.assertEqual(later_pick_points([{"points": .8}, {"points": .7}]), 1.0)
        self.assertEqual(later_pick_effects({**row, "kind": "ban"}, chances, scouting, self.catalog, "FlyQuest"), [])
        self.assertEqual(later_pick_effects(row, chances, None, self.catalog, "FlyQuest"), [])

    def test_rank_weight_applies_once(self):
        evidence = [{**reason("Deny Gnar", "Detail.", .6, "Gnar"), "champion": "Gnar"}]
        row = {"id": "Rumble", "kind": "pick", "score": 24.0, "scoutingPoints": 0.0, "stagePoints": 0.0,
               "duoPoints": 0.0, "strategyPoints": 0.0, "laterEvidence": evidence, "laterPoints": .6}
        projection = None, None, [], []
        plain = rank_option(row, CandidateSlate([], [], {**LEGACY, "later": 0.0}, None, False), projection)
        slate = CandidateSlate([], [], {**LEGACY, "later": .5}, None, False)
        weighted = rank_option(row, slate, projection)
        self.assertAlmostEqual(weighted["rankScore"] - plain["rankScore"], .3)
        self.assertEqual(weighted["laterPickReasons"][0]["rawPoints"], .6)
        again = rank_option(weighted, slate, projection)
        self.assertEqual(again["rankScore"], weighted["rankScore"])
        self.assertEqual([entry["label"] for entry in again["laterPickReasons"]], ["Deny Gnar"])

    def test_card_groups_fearless_and_later_pick_effects_after_win_rate(self):
        state = default_state()
        home = {"games": 12, "picks": {"Azir": 1, "Jinx": 7, "Orianna": 1}}
        enemy = {"games": 12, "picks": {"Azir": 7, "Jinx": 1, "Orianna": 6}}
        fearless = evaluate_fearless("Azir", "pick", self.catalog, ["Jinx"], home, enemy,
                                     {"Jinx": .6}, {"Azir": 1.0, "Orianna": .5}, future_games(state))
        self.assertEqual({entry["label"] for entry in fearless if entry.get("champion")},
                         {"Deny Azir", "Deny Orianna", "Preserve Jinx"})
        later = [{**reason("Deny Ahri", "Detail.", 0.0, "Ahri (+400 Mid gold, 9 games)"), "champion": "Ahri",
                  "rawPoints": .3},
                 {**reason("Exposed to Syndra", "Detail.", 0.0, "Syndra (20/30 wins head-to-head)"),
                  "champion": "Syndra", "rawPoints": -.2}]
        row = {
            "id": "Azir", "kind": "pick", "pickStage": "Late pick", "draftDelta": .2,
            "scoutingReasons": [], "stageReasons": [], "duoReasons": [], "strategyReasons": [],
            "shortlistReasons": [reason("Our comfort", "Comfort pick.", 1)],
            "fearlessReasons": fearless, "fearlessPoints": .1, "laterPickReasons": later, "laterRankPoints": 0.0,
        }
        sample = {"games": 10, "picks": {}}
        card = recommendation_reasons(row, None, sample, sample, self.config)
        labels = [entry["label"] for entry in card]
        self.assertNotIn("Deny Azir", labels)
        # Denying and keeping champions are gains; both land on the one gain line.
        self.assertEqual(labels.count("Fearless gain"), 1)
        self.assertNotIn("Fearless cost", labels)
        self.assertLess(labels.index("Win rate"), labels.index("Later pick effect"))
        self.assertLess(labels.index("Later pick effect"), labels.index("Fearless gain"))
        text = next(entry["text"] for entry in card if entry["label"] == "Fearless gain")
        # Team names keep the text right on either side's cards.
        team, opponent = self.config["team"], self.config["opponent"]
        self.assertIn(f"takes Azir and Orianna away from {opponent}", text)
        self.assertIn(f"keeps Jinx open for {team}", text)
        effect = next(entry for entry in card if entry["label"] == "Later pick effect")
        self.assertEqual(effect["text"], "Could deny Ahri (+400 Mid gold, 9 games) in this game. "
                                         "Exposed to Syndra (20/30 wins head-to-head).")
        self.assertTrue(effect["context"])


if __name__ == "__main__":
    unittest.main()
