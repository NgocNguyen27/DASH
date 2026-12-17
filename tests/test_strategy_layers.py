from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from draft_room.analysis.responses import ResponseHistory
from draft_room.analysis.strategic import attach_evidence, lane_signal, player_roles, proficiency, resource_loss, strategy_points
from draft_room.analysis.trade import response_tree
from draft_room.backtests.responses import snapshots
from draft_room.domain.champions import Catalog
from draft_room.domain.state import default_state, schedule, validate
from draft_room.grid.scouting import ordered_pair
from draft_room.web.server import App
from tests.test_responses import fixture


class StrategyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = Catalog(self.root/"champions.json")

    def test_defaults_and_saved_modes(self):
        config = validate({}, self.catalog)["config"]
        self.assertTrue(config["phaseWeights"])
        self.assertFalse(config["packages"])
        self.assertFalse(config["strategyMode"])
        old = dict(expanded=True, rerank=True, contextual=True)
        self.assertFalse(validate({"config":old}, self.catalog)["config"]["phaseWeights"])
        for mode in ("trade","lane","proficiency","resources","all"):
            state = default_state()
            state["config"]["strategyMode"] = mode
            self.assertEqual(validate(state, self.catalog)["config"]["strategyMode"], mode)

    def test_tree_tracks_actual_worst_legal_path(self):
        order = schedule("blue")
        def choices(side, ours, theirs, kind, i, last):
            return [(9., "Vi"), (1., "Ashe"), (.5, "Jinx"), (.1, "Ahri")]
        read = response_tree(order, 7, 9, "blue", choices, (("Vi",), ()), "Vi")
        ids = [m["id"] for m in read["worst"]]
        self.assertEqual(len(set(ids)),2)
        self.assertNotIn("Vi", ids)
        self.assertGreater(read["paths"], 1)
        self.assertLessEqual(read["floor"], read["expected"])
        self.assertIsNone(response_tree(order, 7, 9, "red", choices, ((),()), "Vi"))

    def test_lane_matchup_and_counterpick_window(self):
        class Planner:
            def plans(self, picks):
                return [{picks[-1]:"Top"}]
        order = schedule("blue")
        lanes = {"Top|"+ordered_pair("A","B"):(-2500,5)}
        def read(i, enemy):
            return lane_signal("A", [{"A":"Top"}], tuple(enemy), [enemy], Planner(), ["A","B"],
                               lanes, order, i, order[i]["side"])
        self.assertEqual(read(16,{})["mode"],"preserve")
        self.assertEqual(read(18,{})["mode"],"blind")
        self.assertLess(read(16,{})["points"],read(18,{})["points"])
        self.assertEqual(read(19,{"B":"Top"})["mode"],"revealed")
        self.assertIsNone(read(19,{}))
        lanes.clear()
        self.assertIsNone(read(16,{}))

    def test_player_form_and_flex_require_distinct_players(self):
        class Roles:
            def roles(self, cid):
                return {"Top":.5,"Mid":.5} if cid=="Flex" else {cid:1}
        profiles = [[(role,0)]*12 + ([("Flex",1)]*3 if role in ("Top","Mid") else [])
                    for role in ("Top","Mid","Jungle","Bot","Support")]
        players = player_roles(profiles, Roles())
        record = proficiency("Flex", [{"Flex":"Top"},{"Flex":"Mid"}], players)
        self.assertEqual(record["flex"], ["Mid","Top"])
        self.assertEqual(record["recent"], 3)
        self.assertGreater(record["form"], 0)
        self.assertIsNone(proficiency("Flex", [{"Flex":"Bot"}], players))

    def test_resource_cost_counts_only_reachable_games(self):
        pools = {"Top":{"A":{"value":1.},"B":{"value":.8},"C":{"value":.1}}}
        self.assertEqual(resource_loss(pools, set(), 0.), {})
        self.assertEqual(resource_loss(pools, set(), 1.)["A"]["loss"], .2)
        self.assertEqual(resource_loss(pools, {"B"}, 1.)["A"]["loss"], .9)
        self.assertEqual(resource_loss(pools, set(), 1.5)["A"]["loss"], .55)
        self.assertNotIn("B",resource_loss(pools, {"B"}, 2.))

    def test_historical_lane_and_player_outcomes_only_use_released_series(self):
        groups = [[fixture("01")], [fixture("02"),fixture("04")], [fixture("03")]]
        groups[0][0].winner_a = 1
        lanes = {g.key:[("Top","A","B",500)] for group in groups for g in group}
        _, data = next(snapshots(groups, {}, [[{"series":2}]], lanes))
        self.assertEqual(data["lane"]["Top|"+ordered_pair("A","B")], (500,1))
        self.assertEqual(data["profiles"]["a"][1], [("Vi",1)])
        self.assertEqual(data["profiles"]["b"][1], [("Viego",0)])

    def test_only_selected_strategy_contributes_points(self):
        signals = {key: {"points": n, "games": 8}
                   for n, key in enumerate(("trade", "lane", "proficiency", "resources"), 1)}
        for mode in ("", *signals, "all"):
            row = {"rotationPoints": 1}
            attach_evidence(row, {"strategy": signals}, mode)
            self.assertEqual(row["strategySignals"].keys(), signals.keys())
            for key, data in row["strategySignals"].items():
                self.assertEqual(data["games"], 8)
                self.assertEqual("points" in data, mode in (key, "all"))
            expected = 10 if mode == "all" else signals[mode]["points"] if mode else 0
            self.assertEqual(row["rotationPoints"], 1 + expected)
            self.assertEqual("signalPoints" in row, bool(mode))

    def test_default_exploration_leaves_scores_unchanged(self):
        state = default_state()
        state["config"].update(team="A",opponent="B",source="grid")
        app = App("http://127.0.0.1:8765",True,self.root,self.root/"absent.db")
        ids = "Gnar Ornn Sejuani Rakan Ivern Braum Vi Jinx Rell Lulu Ashe Viego Gwen Aatrox Gragas Poppy Azir Ahri Renekton Jax".split()
        moves = [dict(m,id=c) for m,c in zip(schedule("blue"),ids)]
        history = ResponseHistory()
        for i in range(10):
            history.add(fixture(str(i)), moves)
        app.responses = history.snapshot()
        state["actions"] = moves[:6]
        sample = dict(games=10,ban_games=10,side=None,bans=Counter(),picks=Counter(ids))
        with patch("draft_room.analysis.coach.analytics_history",return_value=(sample,sample)):
            def options():
                return app.full_state(state)["analysis"]["recommendations"]
            normal = options()
            with patch("draft_room.analysis.rotation.plan_packages"), \
                 patch("draft_room.analysis.rotation.evaluate_layers"), \
                 patch("draft_room.analysis.rotation.response_tree", return_value=None):
                control = options()
            def scores(rows):
                return [(r["id"], r["rankScore"], r["rotationPoints"]) for r in rows]
            self.assertEqual(scores(normal), scores(control))
            self.assertNotIn("signalPoints", normal[0])
            self.assertNotIn("points", normal[0]["strategySignals"]["trade"])
            self.assertNotIn("points", normal[0]["explorationPackage"])
            self.assertTrue(any(b["worst"] for b in normal[0]["branches"]))
            self.assertTrue(normal[0]["branches"][0]["package"])
            state["config"]["strategyMode"] = "all"
            row = options()[0]
            self.assertEqual(row["signalPoints"],strategy_points(row["strategySignals"],"all"))
            self.assertTrue(any(b["worst"] for b in row["branches"]))
            state["config"].update(strategyMode="", packages=True)
            package = options()[0]
            self.assertIn("points", package["package"])
            self.assertNotIn("explorationPackage", package)
            self.assertTrue(package["branches"][0]["package"])
