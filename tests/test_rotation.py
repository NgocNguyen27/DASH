import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from draft_room.analysis.coach import score_options
from draft_room.analysis.game_patterns import analyze_patterns, jungle_summary, route_forecast
from draft_room.analysis.rotation import rotation_lines
from draft_room.backtests.draft_strategy import fold_inputs
from draft_room.domain.champions import Catalog, ROLES
from draft_room.domain.state import default_state, schedule, validate
from tests.test_game_patterns import ENEMY, OURS, game, lanes


class RotationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = Catalog(Path(temp.name) / "champions.json")
        self.home = dict(picks=Counter(Vi=8, Jinx=6, Lulu=5), bans=Counter(), games=12, ban_games=12)
        self.away = dict(picks=Counter(Gnar=9, Sejuani=7, Viktor=5), bans=Counter(), games=12, ban_games=12)
        self.state = default_state()
        self.state["config"].update(rotation=True, responses=False, hybrid=False)

    def test_bans_block_every_followup_and_change_the_reply(self):
        self.state["config"]["disabled"] = ["Jinx"]
        self.state["games"] = [{"actions": [{"id": "Viktor", "kind": "pick"}]}]
        lines = rotation_lines(self.state, self.catalog, self.home, self.away, {}, ["Gnar", "Ornn", "Jinx"])
        self.assertEqual(set(lines), {"Gnar", "Ornn"})
        for root, line in lines.items():
            moves = line["moves"]
            self.assertEqual(len(moves), 8)
            ids = [move["id"] for move in moves]
            self.assertFalse({root, "Viktor", "Jinx"}.intersection(ids))
            self.assertEqual(len(set(ids)), len(ids))
            self.assertLessEqual(abs(line["points"]), .35)
        self.assertNotEqual(lines["Gnar"]["moves"], lines["Ornn"]["moves"])

    def test_exploration_preserves_utility_and_main_line(self):
        args = (self.state, self.catalog, self.home, self.away, {}, ["Gnar", "Ornn"])
        base = rotation_lines(*args)
        expanded = rotation_lines(*args, explore=True)
        for cid, row in expanded.items():
            alternatives = row.pop("alternatives")
            self.assertTrue(alternatives)
            self.assertNotIn(row["moves"], alternatives)
            self.assertEqual(row, base[cid])

    def test_pick_includes_pair_and_response_in_actual_order(self):
        self.state["config"].update(first="red", side="red")
        order = schedule("red")
        bans = ["Gragas", "Gwen", "Ashe", "Galio", "Elise", "Diana"]
        self.state["actions"] = [dict(turn, id=cid) for turn, cid in zip(order, bans)]
        line = rotation_lines(self.state, self.catalog, self.home, self.away, {}, ["Vi"])["Vi"]
        self.assertEqual([move["side"] for move in line["moves"]], ["blue", "blue", "red", "red"])
        self.assertFalse(set(bans + ["Vi"]).intersection(m["id"] for m in line["moves"]))
        self.assertEqual(len(self.state["actions"]), 6)

    def test_setting_controls_app_and_survives_validation(self):
        state = validate(self.state, self.catalog)
        for enabled in (True, False):
            _, rows, _ = score_options(state, self.catalog, self.home, self.away, schedule("blue")[0],
                                       None, None, {}, {})
            self.assertEqual(bool(rows[0].get("rotationMoves")), enabled)
            if enabled:
                self.assertIn("Red ban", rows[0]["summary"])
            state["config"]["rotation"] = False

    def test_fold_excludes_same_day_and_later_series(self):
        groups = [[SimpleNamespace(day=day)] for day in ("01", "02", "03", "03", "04")]
        with patch("draft_room.backtests.draft_strategy.role_snapshot", return_value={}) as snapshot, \
                patch("draft_room.backtests.draft_strategy.final_model") as fit:
            fold_inputs(None, None, groups, list(range(5)), 3)
        self.assertEqual(snapshot.call_args.args[2], groups[:2])
        self.assertEqual(fit.call_args.args[0], [0, 1])

    def test_undetected_and_tied_visits_are_not_predictions(self):
        rows = [{"visits": dict(Top=0, Mid=0, Bot=0)} for _ in range(6)]
        summary = jungle_summary(rows)
        self.assertEqual(summary["styles"], {"unknown": 6})
        self.assertIsNone(route_forecast(rows, summary)[0])
        for i, row in enumerate(rows):
            row["firstLane"] = "Top" if i % 2 else "Mid"
        self.assertIsNone(route_forecast(rows, {})[0])

    def test_mid_only_excludes_jungle_gold_and_missing_top_is_unknown(self):
        archive = []
        for index in range(4):
            data = lanes(mid=0, jungle=-2000)
            if index:
                data["Top"] = {}
            archive += game(index, ("Ornn", "Viego", *OURS[2:]), ENEMY, data)
        plans = [dict(zip(picks, ROLES)) for picks in (OURS, ENEMY)]
        result = analyze_patterns(archive, *plans, self.catalog, ("A", "B"))
        top, mid, _ = result["lanes"]
        self.assertEqual(top["verdict"], "unknown")
        self.assertNotIn("even", top["action"])
        self.assertEqual(mid["verdict"], "even")
        self.assertFalse(mid["planEligible"])
        self.assertNotIn("2v2", mid["action"])
