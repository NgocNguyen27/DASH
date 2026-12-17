import json
import tempfile
import unittest
from pathlib import Path

from draft_room.analysis.coach import CandidateSlate, rank_option
from draft_room.analysis.match_model import grid_database_signature
from draft_room.analysis.ranking_policy import FINAL_KEYS, FINAL_VERSION, LEGACY, load_final_ranking, with_final
from draft_room.analysis.recommend_evidence import CATEGORIES
from draft_room.backtests.outcome_ranking import adopted, per_series, rank_of, summarize


def candidate(cid, fit, lane=0.0, swing=0.0):
    return {"id": cid, "name": cid, "priority": fit, "fit": fit, **dict.fromkeys(CATEGORIES, 0.0),
            "Lane gold": lane, "stage": 0.0, "duo": 0.0, "strategy": 0.0, "later": 0.0,
            "swing": swing, "fearlessRaw": 0.0}


def record(series, game, won, actual, chance=.5):
    meta = {"series": series, "game": game, "won": won, "actual": actual, "chance": chance}
    return meta, [candidate("A", 2.0), candidate("B", 1.0, lane=1.5), candidate("C", .5)]


WEIGHTS = {"draft": 0.0, "fit": 1.0, **dict.fromkeys(CATEGORIES, 0.0), "fearless": 0.0, "stage": 1.0,
           "duo": 1.0, "strategy": 1.0, "later": 0.0}


class OutcomeRankingTest(unittest.TestCase):
    def test_reweighting_changes_the_order(self):
        row = record(1, "g", True, "B")
        self.assertEqual(rank_of(row, WEIGHTS), 2)
        self.assertEqual(rank_of(row, {**WEIGHTS, "Lane gold": 1.0}), 1)
        self.assertEqual(rank_of(record(1, "g", True, "Z"), WEIGHTS), 0)
        missing = (row[0], [{**entry, "swing": None if entry["id"] == "B" else 0.0} for entry in row[1]])
        self.assertEqual(rank_of(missing, {**WEIGHTS, "Lane gold": 1.0}), 3)

    def test_win_gap_compares_winner_and_loser_actions_in_close_games(self):
        records = [record(1, "g1", True, "A"), record(1, "g1", False, "C"),
                   record(2, "g2", True, "C", chance=.8), record(2, "g2", False, "A", chance=.8)]
        stats = summarize(per_series(records, [rank_of(row, WEIGHTS) for row in records]))
        self.assertEqual(stats["games"], 2)
        self.assertEqual(stats["close_games"], 1)
        self.assertAlmostEqual(stats["close_win_gap"], 2 / 12)
        self.assertAlmostEqual(stats["win_gap"], 0.0)
        self.assertAlmostEqual(stats["top3"], 1.0)
        self.assertAlmostEqual(stats["mrr_at_3"], (1 + 1 / 3) / 2)

    def test_final_weights_reweight_raw_evidence_once(self):
        row = {"id": "Azir", "kind": "pick", "score": 24.0, "scoutingPoints": .4, "stagePoints": .2,
               "duoPoints": 0.0, "strategyPoints": .2,
               "scoutingReasons": [{"label": "Allied pairing", "category": "Pairings", "points": .4, "rawPoints": .8}]}
        projection = None, None, [], []
        final = {**WEIGHTS, "fit": .5, "Pairings": .5, "strategy": 1.5}
        tuned = rank_option(row, CandidateSlate([], [], {**LEGACY, "final": final}, None, True), projection)
        self.assertAlmostEqual(tuned["rankScore"], .5 + .4 + .2 + .3)
        self.assertEqual(tuned["finalWeights"], final)
        live = rank_option(row, CandidateSlate([], [], {**LEGACY, "shortlist": 1.0}, None, True), projection)
        self.assertAlmostEqual(live["rankScore"], 1 + .4 + .2 + .2)

    def test_final_weights_load_only_for_the_same_database(self):
        with tempfile.TemporaryDirectory() as temp:
            database, path = Path(temp) / "grid.sqlite3", Path(temp) / "final.json"
            database.write_bytes(b"grid")
            weights = {"pick": dict.fromkeys(FINAL_KEYS, 1.0)}
            path.write_text(json.dumps({"version": FINAL_VERSION, "database_sha256": grid_database_signature(database),
                                        "weights": weights}), encoding="utf-8")
            self.assertEqual(load_final_ranking(path, database), weights)
            policies = with_final({"pick": LEGACY, "ban": LEGACY}, weights)
            self.assertIn("final", policies["pick"])
            self.assertNotIn("final", policies["ban"])
            database.write_bytes(b"other import")
            self.assertEqual(load_final_ranking(path, database), {})

    def test_adoption_needs_an_agreement_gain_without_a_win_loss(self):
        live = {**WEIGHTS}
        tuned = {**WEIGHTS, "fit": .5}

        def result(top3, close):
            return {"live": live, "validation": {"Agreement": {"weights": tuned, "intervals": {
                "top3": top3, "close_win_gap": close}}}}

        self.assertEqual(adopted(result([.006, .02], [-.006, .014])), tuned)
        self.assertIsNone(adopted(result([-.001, .02], [-.006, .014])))
        self.assertIsNone(adopted(result([.006, .02], [-.02, -.001])))


if __name__ == "__main__":
    unittest.main()
